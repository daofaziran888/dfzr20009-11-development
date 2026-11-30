"""评级申报领域服务：消费联合考评凭据做评议，保留签字与分数的历史快照。

* 走了联合考评的考核，只有实操分和平时分两部分签字齐全且当前有效时，
  申报才能使用这份凭据；
* 申报时把当时的签字归属和分数复制成快照，之后换人、撤权都不改写它；
* 凭据缺项时申报不通过，但原申报保持原状，补签后可以继续办理。
"""
from __future__ import annotations

from typing import Any

from app.services import joint_engine
from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "申报材料"
    OPERATION_TERM = "提交申报"
    ACTION_HOLD = None
    LIST_FIELDS = ["申报级别", "技艺类别", "推荐单位", "材料提交日", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["申报级别", "技艺类别", "推荐单位"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交申报": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action_payload(
        self, entry_id: int, action: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "核验凭据":
            return self.verify(entry_id)
        return self.run_action(entry_id, action)

    def verify(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """查看服务端受理的实际签字；只读，不消费凭据。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        assessment_id = entry.get("assessment_id")
        if not assessment_id and entry.get("apprentice_id"):
            assessment_id = _latest_joint_assessment(int(entry["apprentice_id"]))
        if not assessment_id:
            return None, "申报材料尚未关联考核记录，没有可核验的联合考评凭据"
        payload = joint_engine.verify_credential(int(assessment_id))
        payload["review_id"] = entry_id
        payload["申报状态"] = entry.get("status")
        payload["已消费凭据"] = entry.get("联合考评凭据")
        return payload, "联合考评凭据已核验"

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        # 提交申报时校验学徒考核是否通过
        if action == "提交申报":
            apprentice_id = entry.get("apprentice_id")
            if apprentice_id:
                apprentice = store.find("apprentice", apprentice_id)
                if apprentice is None:
                    return None, f"关联学徒ID {apprentice_id} 不存在"
                if apprentice.get("status") != "已确认":
                    return None, f"学徒 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认学徒记录"
                # 检查考核记录
                assessments = store.cross_ref("assessment", "apprentice_id", apprentice_id)
                passed = [a for a in assessments if a.get("result") == "pass" and a.get("status") == "已确认"]
                if not passed:
                    return None, f"学徒 {apprentice.get('学员姓名', '')} 没有已通过的考核记录，无法进行评级申报"
                # 自动关联考核记录：优先本轮联合考评
                joint = [a for a in passed if _is_joint(a)]
                chosen = joint[0] if joint else passed[0]
                entry["assessment_id"] = chosen["id"]

                if _is_joint(chosen):
                    credential = joint_engine.find_credential(chosen["id"])
                    if credential is None:
                        return None, "本轮考核走联合考评，但尚未建立联合考评凭据，无法提交申报"
                    verification = joint_engine.verify_credential(chosen["id"])
                    if not verification.get("完整") or not verification.get("有效"):
                        missing = "；".join(verification.get("缺项") or []) or "签字缺项"
                        # 原案保留：不改变申报状态，补签后可以继续办理。
                        return None, (
                            f"联合考评凭据缺项，评级暂不能使用该考评：{missing}。"
                            "原申报已保留，可在补签后继续办理"
                        )
                    entry["联合考评凭据"] = joint_engine.snapshot_credential(credential)
                    entry["联合考评凭据"]["消费时间"] = joint_engine.normalize_time()
                    entry["联合考评凭据"]["申报ID"] = entry_id
                    credential["status"] = "已消费"
                    credential["pending"] = False
                    credential["消费申报"] = entry_id
                    credential["消费时间"] = entry["联合考评凭据"]["消费时间"]
                    joint_engine._append_history(
                        credential,
                        {
                            "事件": "评级申报消费凭据",
                            "发生时间": credential["消费时间"],
                            "判定": "已消费",
                            "申报ID": entry_id,
                            "实操签字": (credential.get(joint_engine.PRACTICAL) or {}).get("签字人"),
                            "实操分数": (credential.get(joint_engine.PRACTICAL) or {}).get("分数"),
                            "平时签字": (credential.get(joint_engine.DAILY) or {}).get("签字人"),
                            "平时分数": (credential.get(joint_engine.DAILY) or {}).get("分数"),
                        },
                    )

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["with_assessment"] = sum(1 for r in rows if r.get("assessment_id"))
        base["with_apprentice"] = sum(1 for r in rows if r.get("apprentice_id"))
        base["with_joint"] = sum(1 for r in rows if r.get("联合考评凭据"))
        return base


def _is_joint(assessment: dict[str, Any]) -> bool:
    return bool(assessment.get("联合考评")) or joint_engine.find_credential(int(assessment.get("id") or 0)) is not None


def _latest_joint_assessment(apprentice_id: int) -> int | None:
    rows = [
        row for row in store.rows("assessment")
        if row.get("apprentice_id") == apprentice_id and _is_joint(row)
    ]
    if not rows:
        return None
    rows.sort(key=lambda row: (row.get("考评日期", ""), row.get("id", 0)))
    return int(rows[-1]["id"])
