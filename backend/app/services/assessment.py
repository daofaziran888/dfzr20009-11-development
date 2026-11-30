"""考核评估领域服务：联合考评签字、汇总、开考，以及考评确认。

考评确认的口径：

* 走了联合考评（存在凭据/签单）的考核，必须实操分和平时分两部分签字都
  完整有效才能确认；
* 没有联合考评记录的旧考核，保持原有的确认方式；
* 签单、预留、开考等都交给 ``joint_engine``，本服务只做入口与状态落档。
"""
from __future__ import annotations

from typing import Any

from app.services import joint_engine
from app.services.base import BaseModuleService
from app.store import store


class AssessmentService(BaseModuleService):
    MODULE = "assessment"
    ENTITY = "考核记录"
    OPERATION_TERM = "确认考评"
    ACTION_HOLD = None
    LIST_FIELDS = ["考核项目", "参评学员", "评分结果", "考评日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["考核项目", "参评学员", "评分结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认考评": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 校验参评学员是否存在且已确认
        apprentice_id = values.get("apprentice_id")
        if apprentice_id is not None:
            aid = int(apprentice_id) if not isinstance(apprentice_id, int) else apprentice_id
            apprentice = store.find("apprentice", aid)
            if apprentice is None:
                return None, [f"参评学员ID {apprentice_id} 不存在"]
            if apprentice.get("status") != "已确认":
                return None, [f"参评学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认学徒"]
            # 自动填充学员姓名
            values["参评学员"] = apprentice.get("学员姓名", values.get("参评学员", ""))

        return super()._create_entry(values)

    # ------------------------------------------------------------------
    # 联合考评入口
    # ------------------------------------------------------------------

    def verify(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        return joint_engine.verify_credential(entry_id), "联合考评凭据已核验"

    def sign_practical(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") == "已撤回":
                return None, f"{self.ENTITY} {entry_id} 已撤回，不能继续签字"
            sheet, message = joint_engine.sign_practical(
                entry,
                judge_no=str(payload.get("judge_no") or payload.get("评委编号") or ""),
                judge_name=str(payload.get("judge_name") or payload.get("评委姓名") or ""),
                score=payload.get("score", payload.get("分数")),
                occurred_at=payload.get("occurred_at"),
            )
            if sheet is not None:
                entry["联合考评"] = True
        return sheet, message

    def sign_daily(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") == "已撤回":
                return None, f"{self.ENTITY} {entry_id} 已撤回，不能继续签字"
            sheet, message = joint_engine.sign_daily(
                entry,
                master_name=str(payload.get("master_name") or payload.get("签字师傅") or payload.get("judge_name") or ""),
                judge_no=str(payload.get("judge_no") or ""),
                score=payload.get("score", payload.get("分数")),
                occurred_at=payload.get("occurred_at"),
            )
            if sheet is not None:
                entry["联合考评"] = True
        return sheet, message

    def aggregate(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            credential, message = joint_engine.aggregate(entry, occurred_at=payload.get("occurred_at"))
        return credential, message

    def start_exam(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            credential, message = joint_engine.start_exam(
                entry,
                sheet_id=payload.get("sheet_id"),
                occurred_at=payload.get("occurred_at"),
            )
        return credential, message

    def authorize(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            apprentice_id = payload.get("apprentice_id") or entry.get("apprentice_id")
            if not apprentice_id:
                return None, "考核记录未关联参评学员，无法授权"
            authorization, message = joint_engine.grant_authorization(
                judge_name=str(payload.get("judge_name") or payload.get("评委姓名") or ""),
                judge_no=str(payload.get("judge_no") or payload.get("评委编号") or ""),
                apprentice_id=int(apprentice_id),
                part=str(payload.get("part") or joint_engine.PRACTICAL),
                granted_at=payload.get("occurred_at"),
                granted_by=str(payload.get("granted_by") or entry.get("负责人", "")),
                remark=str(payload.get("remark") or ""),
            )
        return authorization, message

    def revoke_authorization(self, entry_id: int, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            authorization, message = joint_engine.revoke_authorization(
                judge_no=str(payload.get("judge_no") or payload.get("评委编号") or ""),
                authorization_id=payload.get("authorization_id"),
                apprentice_id=payload.get("apprentice_id") or entry.get("apprentice_id"),
                revoked_at=payload.get("occurred_at"),
                reason=str(payload.get("reason") or payload.get("remark") or ""),
            )
        return authorization, message

    # ------------------------------------------------------------------
    # 状态流转
    # ------------------------------------------------------------------

    def run_action_payload(
        self, entry_id: int, action: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        dispatch = {
            "签实操分": self.sign_practical,
            "签平时分": self.sign_daily,
            "汇总签字": self.aggregate,
            "实际开考": self.start_exam,
            "授权评委": self.authorize,
            "撤回授权": self.revoke_authorization,
            "核验凭据": lambda eid, _payload: self.verify(eid),
        }
        handler = dispatch.get(action)
        if handler is not None:
            return handler(entry_id, payload)
        return self.run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认考评" and (entry.get("联合考评") or joint_engine.find_credential(entry_id)):
            credential, _ = joint_engine.aggregate(entry)
            if not credential.get("完整"):
                missing = "；".join(credential.get("缺项") or []) or "签字缺项"
                return None, f"联合考评签字不完整，不能确认考评：{missing}"
            entry["联合考评分"] = {
                part: (credential.get(part) or {}).get("分数")
                for part in joint_engine.PARTS
            }
            entry["评分结果"] = (
                f"实操{entry['联合考评分'][joint_engine.PRACTICAL]}分/"
                f"平时{entry['联合考评分'][joint_engine.DAILY]}分"
            )
            entry["result"] = (
                "pass"
                if all(_score_value(v) >= 60 for v in entry["联合考评分"].values())
                else "fail"
            )
            entry["凭据ID"] = credential.get("id")

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["passed"] = sum(1 for r in rows if r.get("result") == "pass")
        base["failed"] = sum(1 for r in rows if r.get("result") == "fail")
        base["joint"] = sum(1 for r in rows if r.get("联合考评"))
        return base


def _score_value(raw: Any) -> float:
    text = str(raw or "").strip()
    digits = "".join(ch for ch in text if ch.isdigit() or ch == ".")
    try:
        return float(digits) if digits else 0.0
    except ValueError:
        return 0.0
