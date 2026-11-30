"""联合考评引擎：外聘评委授权、实操/平时两部分签字、考位预留与凭据汇总。

几条贯穿全流程的规则：

* 外聘评委只签授权范围内的学员，而且只能签「实操分」；「平时分」只能由
  学员当前的指导师傅签。
* 签字发生时按发生时间核对授权并留档；撤权会作废尚未汇总的在途签字，
  汇总窗口同时收到签字与撤权时以撤权为准。
* 一张实操签单占用一个考位（默认一席），未获考位的签单进入候补；签单
  被拒收或开考落选时，预留凭据在对应时刻释放并记录原因。
* 只有两部分签字齐全且当前仍然有效时，联合考评凭据才算完整；评级申报
  消费凭据时复制当时的签字和分数，之后换人或撤权都不改写历史快照。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.config import settings
from app.store import store

PRACTICAL = "实操分"
DAILY = "平时分"
PARTS = (PRACTICAL, DAILY)

AUTH_MODULE = "judge_authorization"
CREDENTIAL_MODULE = "joint_credential"
SHEET_MODULE = "sign_sheet"
SEAT_MODULE = "assessment_seat"


# ---------------------------------------------------------------------------
# 时间与序号：全部落成可比较、可排序的字符串/整数，历史记录不依赖“现在”。
# ---------------------------------------------------------------------------

def _score(value: Any) -> str:
    """校验并规范分数：必须是 0–100 的数字。"""
    if value in (None, ""):
        raise ValueError("缺少分数，无法签字")
    try:
        number = float(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"分数必须是 0–100 的数字：{value}") from exc
    if not 0 <= number <= 100:
        raise ValueError(f"分数必须在 0–100 之间：{value}")
    return str(value).strip()


def normalize_time(value: Any = None) -> str:
    """把动作里的发生时间规范成 ISO 字符串；缺省取服务端当前时间。"""
    if value in (None, ""):
        return datetime.now().replace(microsecond=0).isoformat()
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value).replace(microsecond=0).isoformat()
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"发生时间格式无法识别：{value}") from exc
    return parsed.replace(microsecond=0, tzinfo=None).isoformat()


def _next_id(module: str) -> int:
    rows = store.rows(module)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _by_id(module: str, entry_id: int) -> dict[str, Any] | None:
    return store.find(module, entry_id)


# ---------------------------------------------------------------------------
# 外聘评委授权
# ---------------------------------------------------------------------------

def grant_authorization(
    *,
    judge_name: str,
    judge_no: str,
    apprentice_id: int,
    part: str = PRACTICAL,
    granted_at: Any = None,
    granted_by: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """登记一条外聘评委授权；授权范围固定到具体学员和实操部分。"""
    part = (part or PRACTICAL).strip()
    if part != PRACTICAL:
        return None, "外聘评委只能签实操分，不能授权平时分"
    if not str(judge_no or "").strip():
        return None, "缺少评委编号，无法登记授权"
    if not str(judge_name or "").strip():
        return None, "缺少评委姓名，无法登记授权"
    apprentice = _by_id("apprentice", int(apprentice_id))
    if apprentice is None:
        return None, f"授权学员ID {apprentice_id} 不存在"
    if apprentice.get("status") != "已确认":
        return None, f"学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认授徒档案"
    try:
        granted = normalize_time(granted_at)
    except ValueError as exc:
        return None, str(exc)
    rows = store.rows(AUTH_MODULE)
    for row in rows:
        if (
            row.get("评委编号") == str(judge_no)
            and row.get("学员ID") == int(apprentice_id)
            and row.get("授权部分") == PRACTICAL
            and row.get("status") == "有效"
        ):
            return None, f"评委 {judge_name} 对学员 {apprentice.get('学员姓名', '')} 已有生效中的实操签字授权"
    entry = {
        "id": _next_id(AUTH_MODULE),
        "status": "有效",
        "pending": False,
        "abnormal": False,
        "评委姓名": judge_name,
        "评委编号": str(judge_no),
        "学员ID": int(apprentice_id),
        "参评学员": apprentice.get("学员姓名", ""),
        "授权部分": PRACTICAL,
        "授权时间": granted,
        "授权序号": store.next_seq(),
        "撤权时间": None,
        "撤权序号": None,
        "撤权原因": "",
        "授权人": granted_by,
        "登记编号": f"JUDG-{_next_id(AUTH_MODULE):04d}",
        "生效版本": "v1.0",
        "备注说明": remark,
    }
    rows.append(entry)
    _touch_credential_if_any(int(apprentice_id), "授权登记", entry)
    return entry, "外聘评委实操签字授权已生效"


def active_authorization(judge_no: str, apprentice_id: int, at: str) -> dict[str, Any] | None:
    """按签字发生时间找到当时有效的授权（撤权之后不再命中）。"""
    candidates = [
        row for row in store.rows(AUTH_MODULE)
        if row.get("评委编号") == str(judge_no)
        and row.get("学员ID") == int(apprentice_id)
        and row.get("授权部分") == PRACTICAL
    ]
    valid = []
    for row in candidates:
        granted = row.get("授权时间") or ""
        revoked = row.get("撤权时间")
        if granted <= at and (not revoked or at < revoked):
            valid.append(row)
    valid.sort(key=lambda row: (row.get("授权时间", ""), row.get("授权序号", 0)))
    return valid[-1] if valid else None


def revoke_authorization(
    *,
    judge_no: str = "",
    authorization_id: int | None = None,
    apprentice_id: int | None = None,
    revoked_at: Any = None,
    reason: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """撤回外聘评委授权；撤权时间之前发生的签字留档仍可回查。"""
    try:
        at = normalize_time(revoked_at)
    except ValueError as exc:
        return None, str(exc)
    rows = store.rows(AUTH_MODULE)
    target = None
    if authorization_id is not None:
        target = next((row for row in rows if row.get("id") == authorization_id), None)
    else:
        candidates = [
            row for row in rows
            if row.get("status") == "有效"
            and (not judge_no or row.get("评委编号") == str(judge_no))
            and (apprentice_id is None or row.get("学员ID") == int(apprentice_id))
        ]
        candidates.sort(key=lambda row: (row.get("授权时间", ""), row.get("id", 0)))
        target = candidates[-1] if candidates else None
    if target is None:
        return None, "没有找到可撤回的外聘评委授权"
    if target.get("status") == "已撤回":
        return target, f"评委 {target.get('评委姓名', '')} 的实操授权已于 {target.get('撤权时间')} 撤回"
    target["status"] = "已撤回"
    target["pending"] = False
    target["abnormal"] = True
    target["撤权时间"] = at
    target["撤权序号"] = store.next_seq()
    target["撤权原因"] = reason or "授权到期或评审安排变更"
    _invalidate_pending_for_authorization(target, at)
    return target, f"外聘评委 {target.get('评委姓名', '')} 的实操签字授权已撤回"


def _invalidate_pending_for_authorization(auth: dict[str, Any], at: str) -> None:
    """撤权时处理已汇总/已开考的签单；在途签单留给汇总环节裁决。"""
    for sheet in store.rows(SHEET_MODULE):
        if sheet.get("授权ID") != auth.get("id"):
            continue
        if sheet.get("status") in ("在途", "候补"):
            sheet["授权状态"] = "已撤回"
            continue
        if sheet.get("status") == "已受理":
            sheet["授权状态"] = "已撤回"
            sheet["status"] = "已失效"
            sheet["abnormal"] = True
            sheet["决定原因"] = f"授权于 {at} 撤回，已签发的实操签字失效"
            release_reservation(sheet, at, "授权撤回")
        elif sheet.get("status") == "已采用":
            sheet["授权状态"] = "已撤回"
            sheet["status"] = "已失效"
            sheet["abnormal"] = True
            sheet["决定原因"] = f"授权于 {at} 撤回，已开考的实操签字失效"
            _reopen_exam_seat(sheet, at, f"授权于 {at} 撤回，签单 {sheet.get('id')} 作废")
    for credential in store.rows(CREDENTIAL_MODULE):
        part = credential.get(PRACTICAL)
        if part and part.get("授权ID") == auth.get("id"):
            credential["有效"] = False
            _append_history(
                credential,
                {
                    "事件": "授权撤回",
                    "部分": PRACTICAL,
                    "签字人": part.get("签字人", ""),
                    "分数": part.get("分数"),
                    "发生时间": at,
                    "判定": "失效",
                    "说明": "已汇总的实操签字因授权撤回失效，未消费的凭据需补签",
                },
            )
            _refresh_credential_state(credential)


def _reopen_exam_seat(sheet: dict[str, Any], at: str, reason: str) -> None:
    """已开考签单被撤权作废时，把考位重新打开，同时保留原来那一场的记录。"""
    seat = find_seat(int(sheet.get("assessment_id") or 0))
    if seat is None:
        return
    seat.setdefault("开考历史", []).append(
        {
            "签单ID": sheet.get("id"),
            "签字人": sheet.get("签字人", ""),
            "分数": sheet.get("分数"),
            "开考时间": seat.get("开考时间"),
            "作废时间": at,
            "原因": reason,
        }
    )
    sheet["预留凭据"] = sheet.get("预留凭据")
    if sheet.get("预留凭据"):
        sheet["预留凭据"]["状态"] = "已释放"
        sheet["预留凭据"]["释放时间"] = at
        sheet["预留凭据"]["释放原因"] = reason
        for record in seat.get("预留记录", []):
            if record.get("编号") == sheet["预留凭据"].get("编号"):
                record["状态"] = "已释放"
                record["释放时间"] = at
                record["释放原因"] = reason
    seat["status"] = "空闲"
    seat["占用签单"] = None
    seat["开考签单"] = None
    seat["开考时间"] = None
    seat["更新时间"] = at
    assessment = _by_id("assessment", int(sheet.get("assessment_id") or 0))
    if assessment is not None:
        assessment["开考失效原因"] = reason
        assessment["开考失效时间"] = at


def _touch_credential_if_any(apprentice_id: int, event: str, payload: dict[str, Any]) -> None:
    for credential in store.rows(CREDENTIAL_MODULE):
        if credential.get("apprentice_id") == apprentice_id and credential.get("status") != "已归档":
            _append_history(
                credential,
                {
                    "事件": event,
                    "评委": payload.get("评委姓名", ""),
                    "评委编号": payload.get("评委编号", ""),
                    "授权ID": payload.get("id"),
                    "发生时间": payload.get("授权时间"),
                    "判定": payload.get("status"),
                },
            )


# ---------------------------------------------------------------------------
# 凭据、考位与签单
# ---------------------------------------------------------------------------

def get_or_create_credential(assessment: dict[str, Any]) -> dict[str, Any]:
    credential = next(
        (row for row in store.rows(CREDENTIAL_MODULE)
         if row.get("assessment_id") == assessment.get("id")),
        None,
    )
    if credential is not None:
        return credential
    rows = store.rows(CREDENTIAL_MODULE)
    entry = {
        "id": _next_id(CREDENTIAL_MODULE),
        "status": "待汇总",
        "pending": True,
        "abnormal": False,
        "assessment_id": assessment.get("id"),
        "apprentice_id": assessment.get("apprentice_id"),
        "考核项目": assessment.get("考核项目", ""),
        "参评学员": assessment.get("参评学员", ""),
        "轮次": "本轮",
        PRACTICAL: None,
        DAILY: None,
        "完整": False,
        "有效": False,
        "缺项": list(PARTS),
        "签单": [],
        "历史": [],
        "创建时间": normalize_time(),
        "更新时间": normalize_time(),
        "登记编号": f"JOIN-{_next_id(CREDENTIAL_MODULE):04d}",
    }
    rows.append(entry)
    return entry


def find_credential(assessment_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(CREDENTIAL_MODULE) if row.get("assessment_id") == assessment_id),
        None,
    )


def get_or_create_seat(assessment: dict[str, Any]) -> dict[str, Any]:
    seat = next(
        (row for row in store.rows(SEAT_MODULE)
         if row.get("assessment_id") == assessment.get("id")),
        None,
    )
    if seat is not None:
        return seat
    rows = store.rows(SEAT_MODULE)
    entry = {
        "id": _next_id(SEAT_MODULE),
        "status": "空闲",
        "pending": False,
        "abnormal": False,
        "assessment_id": assessment.get("id"),
        "考核项目": assessment.get("考核项目", ""),
        "参评学员": assessment.get("参评学员", ""),
        "容量": settings.assessment_seat_capacity,
        "占用签单": None,
        "预留记录": [],
        "开考签单": None,
        "开考时间": None,
        "更新时间": normalize_time(),
        "登记编号": f"SEAT-{_next_id(SEAT_MODULE):04d}",
    }
    rows.append(entry)
    return entry


def seat_free(seat: dict[str, Any]) -> bool:
    return seat.get("占用签单") is None and seat.get("status") in ("空闲", "已预留")


def reserve_seat(seat: dict[str, Any], sheet: dict[str, Any], at: str, reason: str = "") -> dict[str, Any]:
    reservation = {
        "编号": f"RSV-{seat['id']:02d}-{sheet['id']:04d}",
        "签单ID": sheet["id"],
        "签字人": sheet.get("签字人", ""),
        "状态": "预留中",
        "签发时间": at,
        "释放时间": None,
        "释放原因": "",
        "说明": reason,
    }
    seat["占用签单"] = sheet["id"]
    seat["status"] = "已预留"
    seat["更新时间"] = at
    seat["预留记录"].append(reservation)
    sheet["预留凭据"] = reservation
    return reservation


def release_reservation(sheet: dict[str, Any], at: str, reason: str) -> None:
    reservation = sheet.get("预留凭据")
    if not reservation or reservation.get("状态") != "预留中":
        return
    reservation["状态"] = "已释放"
    reservation["释放时间"] = at
    reservation["释放原因"] = reason
    assessment_id = sheet.get("assessment_id")
    seat = find_seat(assessment_id)
    if seat:
        # 坐席里的预留记录与签单上的副本是两条反序列化后的记录，按编号同步。
        for record in seat.get("预留记录", []):
            if record.get("编号") == reservation.get("编号"):
                record["状态"] = "已释放"
                record["释放时间"] = at
                record["释放原因"] = reason
        if seat.get("占用签单") == sheet.get("id"):
            seat["占用签单"] = None
            if seat.get("status") != "已开考":
                seat["status"] = "空闲"
            seat["更新时间"] = at


def find_seat(assessment_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(SEAT_MODULE) if row.get("assessment_id") == assessment_id),
        None,
    )


def _append_history(credential: dict[str, Any], event: dict[str, Any]) -> None:
    event = dict(event)
    event.setdefault("序号", store.next_seq())
    event.setdefault("记录时间", normalize_time())
    credential.setdefault("历史", []).append(event)
    credential["更新时间"] = event.get("发生时间") or event["记录时间"]


def _credential_sheets(credential: dict[str, Any]) -> list[dict[str, Any]]:
    ids = set(credential.get("签单") or [])
    return [row for row in store.rows(SHEET_MODULE) if row.get("id") in ids]


def _record_sheet(credential: dict[str, Any], sheet: dict[str, Any], event: str) -> None:
    ids = credential.setdefault("签单", [])
    if sheet["id"] not in ids:
        ids.append(sheet["id"])
    _append_history(
        credential,
        {
            "事件": event,
            "部分": sheet.get("部分"),
            "签单ID": sheet["id"],
            "签字人": sheet.get("签字人", ""),
            "评委编号": sheet.get("评委编号", ""),
            "分数": sheet.get("分数"),
            "发生时间": sheet.get("发生时间"),
            "判定": sheet.get("status"),
            "授权状态": sheet.get("授权状态", ""),
        },
    )


# ---------------------------------------------------------------------------
# 签实操分 / 签平时分
# ---------------------------------------------------------------------------

def sign_practical(
    assessment: dict[str, Any],
    *,
    judge_no: str,
    judge_name: str = "",
    score: Any,
    occurred_at: Any = None,
) -> tuple[dict[str, Any] | None, str]:
    """外聘评委签实操分：核对授权、占用考位，并登记一张签单。"""
    if not str(judge_no or "").strip():
        return None, "缺少评委编号，无法签实操分"
    try:
        score = _score(score)
    except ValueError as exc:
        return None, str(exc)
    apprentice_id = assessment.get("apprentice_id")
    if not apprentice_id:
        return None, "考核记录未关联参评学员，无法签实操分"
    apprentice = _by_id("apprentice", int(apprentice_id))
    if apprentice is None or apprentice.get("status") != "已确认":
        name = (apprentice or {}).get("学员姓名", str(apprentice_id))
        status = (apprentice or {}).get("status", "不存在")
        return None, f"学员 {name} 状态为 {status}，须先确认授徒档案才能联合考评"
    try:
        occurred = normalize_time(occurred_at)
    except ValueError as exc:
        return None, str(exc)
    auth = active_authorization(str(judge_no), int(apprentice_id), occurred)
    credential = get_or_create_credential(assessment)
    for existing in _credential_sheets(credential):
        if (
            existing.get("部分") == PRACTICAL
            and existing.get("评委编号") == str(judge_no)
            and existing.get("授权状态") != "无有效授权"
            and existing.get("status") in ("在途", "候补", "已受理", "已采用")
        ):
            return existing, (
                f"评委 {judge_no} 已在本轮提交过实操签字（签单 {existing.get('id')}），"
                "不能重复签字；如需换人请先撤权再签"
            )
    seat = get_or_create_seat(assessment)
    sheet = {
        "id": _next_id(SHEET_MODULE),
        "status": "在途",
        "pending": True,
        "abnormal": False,
        "assessment_id": assessment.get("id"),
        "apprentice_id": int(apprentice_id),
        "参评学员": assessment.get("参评学员", ""),
        "部分": PRACTICAL,
        "签字人": judge_name or (auth or {}).get("评委姓名", ""),
        "评委编号": str(judge_no),
        "分数": score,
        "发生时间": occurred,
        "受理序号": store.next_seq(),
        "授权ID": auth.get("id") if auth else None,
        "授权状态": "授权有效" if auth else "无有效授权",
        "决定": "待汇总",
        "决定原因": "",
        "预留凭据": None,
        "汇总时间": None,
        "登记编号": f"SIGN-{_next_id(SHEET_MODULE):04d}",
    }
    store.rows(SHEET_MODULE).append(sheet)
    _record_sheet(credential, sheet, "提交实操签字")

    if auth is None:
        # 无授权的签字也留档，等汇总时统一裁决为拒收。
        sheet["决定原因"] = "签字发生时没有覆盖该学员的实操签字授权"
        return sheet, "外聘评委未获该学员的实操签字授权，签单待汇总拒收"

    if seat_free(seat):
        reserve_seat(seat, sheet, occurred, "实操签字占用考位")
        sheet["status"] = "在途"
        return sheet, f"实操签字已受理，预留凭据 {sheet['预留凭据']['编号']} 已签发，剩余 {0 if seat['容量'] <= 1 else seat['容量'] - 1} 席"

    sheet["status"] = "候补"
    sheet["决定原因"] = f"考位 {seat.get('登记编号')} 已被签单 {seat.get('占用签单')} 占用，进入候补"
    return sheet, f"考位已被签单 {seat.get('占用签单')} 占用，签单进入候补，剩余 0 席"


def sign_daily(
    assessment: dict[str, Any],
    *,
    master_name: str,
    judge_no: str = "",
    score: Any,
    occurred_at: Any = None,
) -> tuple[dict[str, Any] | None, str]:
    """指导师傅签平时分；外聘评委不能改动这一部分。"""
    if judge_no:
        return None, "外聘评委只能签授权内学员的实操分，不能改动指导师傅已签的平时分"
    if not str(master_name or "").strip():
        return None, "缺少签字师傅，无法签平时分"
    try:
        score = _score(score)
    except ValueError as exc:
        return None, str(exc)
    apprentice_id = assessment.get("apprentice_id")
    apprentice = _by_id("apprentice", int(apprentice_id)) if apprentice_id else None
    if apprentice is None:
        return None, "考核记录未关联参评学员，无法签平时分"
    if apprentice.get("status") != "已确认":
        return None, f"学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认授徒档案才能联合考评"
    try:
        occurred = normalize_time(occurred_at)
    except ValueError as exc:
        return None, str(exc)
    credential = get_or_create_credential(assessment)
    current_master = apprentice.get("指导师傅", "")
    sheet = {
        "id": _next_id(SHEET_MODULE),
        "status": "在途",
        "pending": True,
        "abnormal": False,
        "assessment_id": assessment.get("id"),
        "apprentice_id": int(apprentice_id),
        "参评学员": assessment.get("参评学员", ""),
        "部分": DAILY,
        "签字人": master_name,
        "评委编号": "",
        "分数": score,
        "发生时间": occurred,
        "受理序号": store.next_seq(),
        "授权ID": None,
        "授权状态": "指导师傅签字" if master_name == current_master else "非现任指导师傅",
        "决定": "待汇总",
        "决定原因": "",
        "预留凭据": None,
        "汇总时间": None,
        "登记编号": f"SIGN-{_next_id(SHEET_MODULE):04d}",
    }
    store.rows(SHEET_MODULE).append(sheet)
    _record_sheet(credential, sheet, "提交平时签字")
    if master_name != current_master:
        sheet["决定原因"] = f"学员当前指导师傅为 {current_master}，{master_name} 无权签平时分"
        return sheet, f"{master_name} 不是学员当前指导师傅（{current_master}），签单待汇总拒收"
    return sheet, "平时签字已受理，待汇总"


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

def _practical_decision(sheet: dict[str, Any], now: str) -> tuple[bool, str, str]:
    """返回（是否受理, 原因, 汇总时的授权状态）。"""
    auth = _by_id(AUTH_MODULE, sheet.get("授权ID")) if sheet.get("授权ID") else None
    occurred = sheet.get("发生时间") or now
    if auth is None:
        return False, "签字发生时没有可核验的外聘评委授权", "无有效授权"
    revoked = auth.get("撤权时间")
    if occurred < (auth.get("授权时间") or ""):
        return False, "签字时间早于授权生效时间", "授权未生效"
    if revoked and occurred >= revoked:
        return False, f"签字发生时授权已于 {revoked} 撤回", "签字时已撤权"
    if revoked and revoked <= now:
        return False, f"授权已于 {revoked} 撤回，尚未汇总的实操签字不再有效", "汇总前已撤权"
    return True, "授权在签字与汇总时均有效", "授权有效"


def _daily_decision(sheet: dict[str, Any], apprentice: dict[str, Any]) -> tuple[bool, str, str]:
    current = apprentice.get("指导师傅", "")
    if sheet.get("签字人") != current:
        return False, f"学员当前指导师傅为 {current}，签单签字人为 {sheet.get('签字人', '')}", "非现任指导师傅"
    return True, "指导师傅签字有效", "指导师傅有效"


def aggregate(assessment: dict[str, Any], *, occurred_at: Any = None) -> tuple[dict[str, Any], str]:
    """汇总本轮所有在途签单：裁决有效性、释放/分配考位、刷新联合凭据。"""
    now = normalize_time(occurred_at)
    credential = get_or_create_credential(assessment)
    seat = get_or_create_seat(assessment)
    apprentice = _by_id("apprentice", int(assessment.get("apprentice_id") or 0))
    if apprentice is None:
        return credential, "考核记录未关联有效学员，无法汇总签字"

    pending = [
        sheet for sheet in _credential_sheets(credential)
        if sheet.get("status") in ("在途", "候补")
    ]
    pending.sort(key=lambda row: (row.get("发生时间", ""), row.get("受理序号", 0), row.get("id", 0)))

    accepted_practical: list[dict[str, Any]] = []
    accepted_daily: list[dict[str, Any]] = []
    rejected: list[str] = []

    for sheet in pending:
        if sheet.get("部分") == PRACTICAL:
            ok, reason, auth_state = _practical_decision(sheet, now)
        else:
            ok, reason, auth_state = _daily_decision(sheet, apprentice)
        sheet["授权状态"] = auth_state
        sheet["汇总时间"] = now
        if not ok:
            sheet["status"] = "已拒收"
            sheet["pending"] = False
            sheet["abnormal"] = True
            sheet["决定"] = "拒收"
            before = sheet.get("预留凭据")
            release_reservation(sheet, now, f"汇总拒收：{reason}")
            sheet["决定原因"] = reason
            rejected.append(f"{sheet.get('部分')}（{sheet.get('签字人')}）：{reason}")
            _append_history(
                credential,
                {
                    "事件": "汇总拒收",
                    "部分": sheet.get("部分"),
                    "签单ID": sheet["id"],
                    "签字人": sheet.get("签字人", ""),
                    "分数": sheet.get("分数"),
                    "发生时间": sheet.get("发生时间"),
                    "判定": "拒收",
                    "授权状态": auth_state,
                    "说明": reason,
                    "释放预留": before.get("编号") if before else None,
                },
            )
            continue
        sheet["决定"] = "受理"
        sheet["pending"] = False
        (accepted_practical if sheet.get("部分") == PRACTICAL else accepted_daily).append(sheet)

    # 实操签单竞争唯一考位：本轮被拒收的占位签单已在上面释放；已受理的
    # 占位签单继续持有考位，不会被后到的汇总挤掉。只有考位空出来时，
    # 才按发生时间先后把考位交给最早的有效候补签单。
    holder = _by_id(SHEET_MODULE, seat.get("占用签单")) if seat.get("占用签单") else None
    if holder is not None and holder.get("status") == "已拒收":
        release_reservation(holder, now, "汇总后不再持有考位")
        holder = None
    for sheet in accepted_practical:
        if seat.get("id") and seat.get("占用签单") is None:
            # 原有预留已在本次汇总中释放时，按发生时间先后重新分配考位。
            reserve_seat(seat, sheet, sheet.get("发生时间") or now, "汇总后获得考位")
            sheet["status"] = "已受理"
        elif seat.get("占用签单") == sheet["id"]:
            sheet["status"] = "已受理"
        else:
            sheet["status"] = "候补"
            sheet["决定原因"] = f"有效签字但本考位已由签单 {seat.get('占用签单')} 预留，等待释放"
    for sheet in accepted_daily:
        sheet["status"] = "已受理"

    # 只有考位持有人（或唯一有效实操签字）能进入凭据；其他签单保留在历史里。
    practical_sheet = None
    holder = _by_id(SHEET_MODULE, seat.get("占用签单")) if seat.get("占用签单") else None
    if holder is not None and holder.get("status") in ("已受理", "已采用", "候补"):
        practical_sheet = holder
    elif credential.get(PRACTICAL) and credential[PRACTICAL].get("签单ID"):
        # 考位暂为空时保留上一份已汇总的实操快照，不因为一次汇总就清空。
        previous = _by_id(SHEET_MODULE, credential[PRACTICAL]["签单ID"])
        if previous is not None and previous.get("status") in ("已受理", "已采用"):
            practical_sheet = previous
    if practical_sheet is None and accepted_practical:
        practical_sheet = accepted_practical[0]

    daily_sheet = None
    if accepted_daily:
        accepted_daily.sort(key=lambda row: (row.get("发生时间", ""), row.get("受理序号", 0)))
        daily_sheet = accepted_daily[-1]
        for older in accepted_daily[:-1]:
            older["决定原因"] = "同一轮已有更晚的平时签字，保留为历史"

    if practical_sheet is not None:
        credential[PRACTICAL] = _part_snapshot(practical_sheet, apprentice)
    if daily_sheet is not None:
        credential[DAILY] = _part_snapshot(daily_sheet, apprentice)
    credential["status"] = "已汇总"
    credential["pending"] = not bool(practical_sheet and daily_sheet)
    _refresh_credential_state(credential)
    _append_history(
        credential,
        {
            "事件": "汇总",
            "发生时间": now,
            "判定": "完整" if credential.get("完整") else "缺项",
            "实操签单": practical_sheet.get("id") if practical_sheet else None,
            "平时签单": daily_sheet.get("id") if daily_sheet else None,
            "占位签单": seat.get("占用签单"),
            "剩余席位": 0 if seat.get("占用签单") else seat.get("容量", 1),
            "拒收": rejected,
        },
    )
    message = "本轮签字已汇总："
    if not practical_sheet:
        message += "实操分缺项；"
    if not daily_sheet:
        message += "平时分缺项；"
    if credential.get("完整"):
        message = f"本轮联合考评凭据完整（实操 {credential[PRACTICAL].get('分数')} / 平时 {credential[DAILY].get('分数')}）"
    return credential, message


def _part_snapshot(sheet: dict[str, Any], apprentice: dict[str, Any]) -> dict[str, Any]:
    return {
        "签单ID": sheet.get("id"),
        "签字人": sheet.get("签字人", ""),
        "签字归属": "外聘评委" if sheet.get("部分") == PRACTICAL else "指导师傅",
        "评委编号": sheet.get("评委编号", ""),
        "分数": sheet.get("分数"),
        "发生时间": sheet.get("发生时间"),
        "受理序号": sheet.get("受理序号"),
        "授权ID": sheet.get("授权ID"),
        "授权状态": sheet.get("授权状态", ""),
        "学员": apprentice.get("学员姓名", ""),
        "指导师傅": apprentice.get("指导师傅", ""),
        "预留凭据": (sheet.get("预留凭据") or {}).get("编号"),
    }


def _refresh_credential_state(credential: dict[str, Any]) -> None:
    """按当前授权和现任指导师傅重算凭据的完整性与缺项。"""
    apprentice = _by_id("apprentice", int(credential.get("apprentice_id") or 0))
    problems: list[str] = []
    practical = credential.get(PRACTICAL)
    daily = credential.get(DAILY)
    if practical:
        auth = _by_id(AUTH_MODULE, practical.get("授权ID")) if practical.get("授权ID") else None
        if auth is None:
            problems.append(f"{PRACTICAL}：签单没有可核验的授权")
        elif auth.get("撤权时间") is not None:
            problems.append(f"{PRACTICAL}：外聘评委授权已于 {auth.get('撤权时间')} 撤回")
        elif practical.get("发生时间", "") < (auth.get("授权时间") or ""):
            problems.append(f"{PRACTICAL}：签字早于授权生效")
    else:
        problems.append(f"{PRACTICAL}：尚未签字")
    if daily:
        if apprentice is None or daily.get("签字人") != apprentice.get("指导师傅"):
            current = apprentice.get("指导师傅", "") if apprentice else ""
            problems.append(f"{DAILY}：签字师傅已不是现任指导师傅（现任 {current}）")
    else:
        problems.append(f"{DAILY}：尚未签字")
    credential["缺项"] = problems
    credential["完整"] = not problems
    credential["有效"] = not problems
    credential["abnormal"] = bool(problems) and credential.get("status") == "已汇总"
    credential["pending"] = not credential["完整"]


# ---------------------------------------------------------------------------
# 开考
# ---------------------------------------------------------------------------

def start_exam(
    assessment: dict[str, Any],
    *,
    sheet_id: int | None = None,
    occurred_at: Any = None,
) -> tuple[dict[str, Any] | None, str]:
    """按有效签单实际开考；落选签单的预留在此刻释放。"""
    now = normalize_time(occurred_at)
    credential = find_credential(int(assessment.get("id") or 0))
    seat = find_seat(int(assessment.get("id") or 0))
    if credential is None or seat is None:
        return None, "本轮尚未登记联合考评签单，无法开考"
    if seat.get("status") == "已开考":
        return credential, f"本轮已凭签单 {seat.get('开考签单')} 于 {seat.get('开考时间')} 开考"
    # 若上一场因撤权作废，考位已重新打开（开考签单为空、开考历史保留），
    # 本次会按新签单重新开考。
    chosen = None
    if sheet_id is not None:
        chosen = _by_id(SHEET_MODULE, sheet_id)
        if chosen is None or chosen.get("assessment_id") != assessment.get("id"):
            return None, f"签单 {sheet_id} 不属于本轮考核"
        if chosen.get("部分") != PRACTICAL:
            return None, "只有实操签单可以占用考位开考"
        if chosen.get("status") not in ("已受理", "候补", "在途"):
            return None, f"签单 {sheet_id} 状态为 {chosen.get('status')}，不能作为开考依据"
        if chosen.get("部分") != PRACTICAL:
            return None, "只有实操签单可以占用考位开考"
    elif seat.get("占用签单"):
        chosen = _by_id(SHEET_MODULE, seat.get("占用签单"))
    if chosen is None:
        return None, "当前没有持有考位的有效实操签单，无法开考"

    seat["status"] = "已开考"
    seat["开考签单"] = chosen["id"]
    seat["开考时间"] = now
    seat["占用签单"] = chosen["id"]
    seat["更新时间"] = now
    chosen["status"] = "已采用"
    chosen["决定"] = "开考采用"
    chosen["决定原因"] = f"凭本签单于 {now} 开考"

    if chosen.get("预留凭据") and chosen["预留凭据"].get("状态") == "预留中":
        # 开考按选中的签单落定，它的预留转为“已采用”。
        chosen["预留凭据"]["状态"] = "已采用"
        for record in (seat.get("预留记录") or []):
            if record.get("编号") == chosen["预留凭据"]["编号"]:
                record["状态"] = "已采用"
    for sheet in _credential_sheets(credential):
        if sheet.get("id") == chosen["id"] or sheet.get("部分") != PRACTICAL:
            continue
        if sheet.get("预留凭据") and sheet["预留凭据"].get("状态") == "预留中":
            release_reservation(sheet, now, "开考落选，释放预留")
        if sheet.get("status") in ("已受理", "候补", "在途"):
            sheet["status"] = "已落选"
            sheet["pending"] = False
            sheet["决定"] = "落选"
            sheet["决定原因"] = f"本轮实际开考凭签单 {chosen['id']}，本签单落选"

    _append_history(
        credential,
        {
            "事件": "开考",
            "发生时间": now,
            "判定": "采用",
            "签单ID": chosen["id"],
            "签字人": chosen.get("签字人", ""),
            "分数": chosen.get("分数"),
            "释放预留": [
                sheet["预留凭据"]["编号"]
                for sheet in _credential_sheets(credential)
                if sheet.get("部分") == PRACTICAL
                and sheet.get("预留凭据")
                and sheet["预留凭据"].get("状态") == "已释放"
            ],
        },
    )
    assessment["实际开考签单"] = chosen["id"]
    assessment["开考签单评委"] = chosen.get("评委编号", "")
    assessment["开考时间"] = now
    return credential, f"本轮已凭签单 {chosen['id']}（{chosen.get('签字人', '')}）开考，落选预留已释放"


# ---------------------------------------------------------------------------
# 凭据核验（供评级申报读取）
# ---------------------------------------------------------------------------

def verify_credential(assessment_id: int) -> dict[str, Any]:
    """返回服务端当前受理的签字与凭据状态；不改写任何记录。"""
    credential = find_credential(int(assessment_id))
    if credential is None:
        return {
            "exists": False,
            "完整": False,
            "有效": False,
            "缺项": ["尚未建立联合考评凭据"],
            "assessment_id": assessment_id,
        }
    _refresh_credential_state(credential)
    seat = find_seat(int(assessment_id))
    sheets = _credential_sheets(credential)
    accepted = [
        {
            "签单ID": sheet.get("id"),
            "部分": sheet.get("部分"),
            "签字人": sheet.get("签字人", ""),
            "评委编号": sheet.get("评委编号", ""),
            "分数": sheet.get("分数"),
            "发生时间": sheet.get("发生时间"),
            "status": sheet.get("status"),
            "决定": sheet.get("决定"),
            "预留凭据": (sheet.get("预留凭据") or {}).get("编号"),
        }
        for sheet in sheets
        if sheet.get("决定") in ("受理", "开考采用") or sheet.get("status") in ("已受理", "已采用", "已落选")
    ]
    return {
        "exists": True,
        "id": credential.get("id"),
        "assessment_id": credential.get("assessment_id"),
        "apprentice_id": credential.get("apprentice_id"),
        "参评学员": credential.get("参评学员"),
        "完整": credential.get("完整"),
        "有效": credential.get("有效"),
        "缺项": credential.get("缺项"),
        PRACTICAL: credential.get(PRACTICAL),
        DAILY: credential.get(DAILY),
        "受理签字": accepted,
        "全部签单": sheets,
        "考位": {
            "登记编号": (seat or {}).get("登记编号"),
            "状态": (seat or {}).get("status") or (seat or {}).get("状态"),
            "容量": (seat or {}).get("容量"),
            "占用签单": (seat or {}).get("占用签单"),
            "开考签单": (seat or {}).get("开考签单"),
            "开考时间": (seat or {}).get("开考时间"),
            "预留记录": (seat or {}).get("预留记录", []),
        },
    }


def snapshot_credential(credential: dict[str, Any]) -> dict[str, Any]:
    """深拷贝一份用于评级申报的不可变快照。"""
    import copy

    return {
        "credential_id": credential.get("id"),
        "assessment_id": credential.get("assessment_id"),
        "apprentice_id": credential.get("apprentice_id"),
        "轮次": credential.get("轮次"),
        "核验时间": normalize_time(),
        "完整": credential.get("完整"),
        "有效": credential.get("有效"),
        PRACTICAL: copy.deepcopy(credential.get(PRACTICAL)),
        DAILY: copy.deepcopy(credential.get(DAILY)),
        "受理签字": copy.deepcopy(verify_credential(int(credential.get("assessment_id") or 0)).get("受理签字", [])),
    }
