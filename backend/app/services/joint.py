"""联合考评凭据、签单与考位台账：薄服务，核心规则集中在 joint_engine。"""
from __future__ import annotations

from typing import Any

from app.services import joint_engine
from app.services.base import BaseModuleService
from app.store import store


class JudgeAuthorizationService(BaseModuleService):
    MODULE = joint_engine.AUTH_MODULE
    ENTITY = "评委授权"
    OPERATION_TERM = "登记授权"
    LIST_FIELDS = [
        "评委姓名", "评委编号", "参评学员", "授权部分", "授权时间",
        "撤权时间", "授权人", "登记编号", "备注说明",
    ]
    REQUIRED_FIELDS = ["评委姓名", "评委编号", "学员ID"]
    STATUS_ORDER = ["有效", "已撤回"]
    ACTION_RULES = {"撤回授权": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回授权"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in ("评委姓名", "评委编号", "学员ID")
            if values.get(field) in (None, "")
        ]
        if missing:
            return None, missing
        entry, message = joint_engine.grant_authorization(
            judge_name=str(values.get("评委姓名", "")).strip(),
            judge_no=str(values.get("评委编号", "")).strip(),
            apprentice_id=int(values.get("学员ID")),
            part=str(values.get("授权部分") or joint_engine.PRACTICAL),
            granted_at=values.get("授权时间"),
            granted_by=str(values.get("授权人", "")),
            remark=str(values.get("备注说明", "")),
        )
        return entry, ([] if entry is not None else [message])

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action != "撤回授权":
            return None, f"动作「{action}」不属于{self.ENTITY}可执行范围"
        if entry.get("status") == "已撤回":
            return entry, f"评委 {entry.get('评委姓名', '')} 的实操授权已于 {entry.get('撤权时间')} 撤回"
        target, message = joint_engine.revoke_authorization(
            authorization_id=entry_id,
            revoked_at=entry.get("occurred_at") or entry.get("撤权请求时间"),
        )
        return target, message

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["active"] = sum(1 for r in rows if r.get("status") == "有效")
        base["revoked"] = sum(1 for r in rows if r.get("status") == "已撤回")
        return base


class JointCredentialService(BaseModuleService):
    MODULE = joint_engine.CREDENTIAL_MODULE
    ENTITY = "联合考评凭据"
    OPERATION_TERM = "核验凭据"
    LIST_FIELDS = [
        "考核项目", "参评学员", "轮次", "完整", "有效", "创建时间",
        "更新时间", "登记编号",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待汇总", "已汇总", "已消费", "已归档"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["complete"] = sum(1 for r in rows if r.get("完整"))
        base["consumed"] = sum(1 for r in rows if r.get("status") == "已消费")
        return base


class SignSheetService(BaseModuleService):
    MODULE = joint_engine.SHEET_MODULE
    ENTITY = "签字单"
    OPERATION_TERM = "登记签字"
    LIST_FIELDS = [
        "参评学员", "部分", "签字人", "评委编号", "分数", "发生时间",
        "状态", "决定", "决定原因", "登记编号",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["在途", "候补", "已受理", "已采用", "已落选", "已拒收", "已失效"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class AssessmentSeatService(BaseModuleService):
    MODULE = joint_engine.SEAT_MODULE
    ENTITY = "考位"
    OPERATION_TERM = "登记考位"
    LIST_FIELDS = ["考核项目", "参评学员", "容量", "占用签单", "开考签单", "开考时间", "更新时间", "登记编号"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["空闲", "已预留", "已开考"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
