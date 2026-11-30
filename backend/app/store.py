"""Durable module records; a write transaction holds its snapshot through validation.

一次事务可以横跨多个模块：嵌套的 ``edit`` 复用同一个 SQLite 连接和同一份
待提交快照，避免在“签字—凭据—授权”这类跨模块动作里出现半写状态。
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
import threading

from app.seed import AUX_ROWS, SEED_ROWS


class _Transaction:
    """A transaction shared by every nested ``store.edit`` call."""

    __slots__ = ("db", "modules")

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.modules: dict[str, list[dict]] = {}


def _max_seq(value) -> int:
    """Find the largest event sequence number in a nested record structure."""
    best = 0
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "seq" and isinstance(item, int):
                best = max(best, item)
            else:
                best = max(best, _max_seq(item))
    elif isinstance(value, list):
        for item in value:
            best = max(best, _max_seq(item))
    return best


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        self._seq_lock = threading.Lock()
        self._seq = 0
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in {**SEED_ROWS, **AUX_ROWS}.items()
                ],
            )
            # 重启后事件序号继续递增，历史签字仍可稳定排序。
            for (encoded,) in db.execute("SELECT records FROM modules"):
                self._seq = max(self._seq, _max_seq(json.loads(encoded)))

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def next_seq(self) -> int:
        """进程内单调递增的事件序号，用于同一时刻多条事件稳定排序。"""
        with self._seq_lock:
            self._seq += 1
            return self._seq

    @contextmanager
    def edit(self, module):
        current = self.active.get()
        if current is not None:
            # 嵌套编辑：复用外层连接，退出时不单独提交，由最外层统一落库。
            if module not in current.modules:
                current.modules[module] = self.read(current.db, module)
            yield
            return

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            transaction = _Transaction(db)
            transaction.modules[module] = self.read(db, module)
            token = self.active.set(transaction)
            try:
                yield
                for name, records in transaction.modules.items():
                    encoded = json.dumps(records, ensure_ascii=False)
                    cursor = db.execute(
                        "UPDATE modules SET records=? WHERE name=?", (encoded, name)
                    )
                    if cursor.rowcount == 0:
                        db.execute(
                            "INSERT OR IGNORE INTO modules VALUES (?,?)", (name, encoded)
                        )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        # 业务模块固定为 18 个；外聘评委授权、联合凭据属于辅助台账，不进看板。
        return sorted(SEED_ROWS)

    def rows(self, module):
        current = self.active.get()
        if current is not None:
            # 事务中访问到的模块都纳入提交范围：联合考评一次动作会同时写
            # 签单、凭据、考位等多个模块，不能在提交时丢掉后写入的那几个。
            if module not in current.modules:
                current.modules[module] = self.read(current.db, module)
            return current.modules[module]
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def cross_ref(self, module, field: str, value):
        """跨模块查询：在指定模块中按字段值查找记录。"""
        rows = self.rows(module)
        return [row for row in rows if row.get(field) == value]

    def cross_ref_one(self, module, field: str, value):
        """跨模块查询单条记录。"""
        results = self.cross_ref(module, field, value)
        return results[0] if results else None

    def cross_exists(self, module, field: str, value) -> bool:
        """检查跨模块记录是否存在。"""
        return any(row.get(field) == value for row in self.rows(module))

    def overview(self):
        # 只统计业务模块，保证运营概览仍是 18 个模块的口径。
        modules = []
        for key in self.module_names():
            rows = self.rows(key)
            modules.append(
                dict(
                    name=key,
                    created=len(rows),
                    pending=sum(bool(r.get("pending")) for r in rows),
                    abnormal=sum(bool(r.get("abnormal")) for r in rows),
                )
            )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
