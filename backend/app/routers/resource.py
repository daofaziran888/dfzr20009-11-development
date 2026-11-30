"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

联合考评的签字、汇总、开考、核验除了通用的 ``/{module}/{id}/actions``
之外，也提供更直白的专用入口，方便评审台和评级申报直接调用。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import (
    ActionPayload,
    ActionResult,
    CredentialActionPayload,
    EntryPayload,
    PageResult,
    SignPayload,
)
from app.services import service_for
from app.services import joint_engine

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/runtime/ledger", response_model=dict)
def runtime_ledger() -> dict[str, Any]:
    """辅助台账快照：授权、凭据、签单、考位，便于核对历史操作。"""
    return {
        "judge_authorization": joint_engine.store.rows(joint_engine.AUTH_MODULE),
        "joint_credential": joint_engine.store.rows(joint_engine.CREDENTIAL_MODULE),
        "sign_sheet": joint_engine.store.rows(joint_engine.SHEET_MODULE),
        "assessment_seat": joint_engine.store.rows(joint_engine.SEAT_MODULE),
    }


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    if entry is None:
        # 领域校验失败时没有可回传的记录，只返回拒收原因。
        return ActionResult(ok=False, message="登记未通过领域校验")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    values = dict(payload.values)
    if payload.occurred_at is not None:
        values.setdefault("occurred_at", payload.occurred_at)
    if payload.remark:
        values.setdefault("remark", payload.remark)
    if hasattr(service, "run_action_payload"):
        entry, message = service.run_action_payload(entry_id, payload.action.strip(), values)
    else:
        entry, message = service.run_action(entry_id, payload.action.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


# ---------------------------------------------------------------------------
# 联合会考评专用入口
# ---------------------------------------------------------------------------

def _assessment(entry_id: int):
    service = require_service("assessment")
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"考核记录 {entry_id} 不存在或已归档")
    return service, entry


@router.post("/assessment/{entry_id}/sign/practical", response_model=ActionResult)
def sign_practical(entry_id: int, payload: SignPayload) -> ActionResult:
    """外聘评委签实操分：核对授权、占用考位并生成签单。"""
    service, _ = _assessment(entry_id)
    entry, message = service.sign_practical(entry_id, payload.model_dump())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/assessment/{entry_id}/sign/daily", response_model=ActionResult)
def sign_daily(entry_id: int, payload: SignPayload) -> ActionResult:
    """指导师傅签平时分；外聘评委不可改动。"""
    service, _ = _assessment(entry_id)
    entry, message = service.sign_daily(entry_id, payload.model_dump())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/assessment/{entry_id}/aggregate", response_model=ActionResult)
def aggregate_signatures(entry_id: int, payload: CredentialActionPayload) -> ActionResult:
    """汇总窗口：同时收到的签字与撤权在这里一并裁决。"""
    service, _ = _assessment(entry_id)
    entry, message = service.aggregate(entry_id, payload.model_dump())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/assessment/{entry_id}/start", response_model=ActionResult)
def start_exam(entry_id: int, payload: CredentialActionPayload) -> ActionResult:
    """按实际采用的签单开考，并释放落选签单的预留。"""
    service, _ = _assessment(entry_id)
    entry, message = service.start_exam(entry_id, payload.model_dump())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/assessment/{entry_id}/authorizations", response_model=ActionResult)
def authorize_judge(entry_id: int, payload: EntryPayload) -> ActionResult:
    """给外聘评委登记覆盖本考核学员的实操签字授权。"""
    service, _ = _assessment(entry_id)
    entry, message = service.authorize(entry_id, payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/assessment/{entry_id}/authorizations/revoke", response_model=ActionResult)
def revoke_judge(entry_id: int, payload: EntryPayload) -> ActionResult:
    """撤回外聘评委授权；撤权前的签字按发生时授权留档。"""
    service, _ = _assessment(entry_id)
    entry, message = service.revoke_authorization(entry_id, payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/assessment/{entry_id}/credential", response_model=dict)
def credential_status(entry_id: int) -> dict[str, Any]:
    """查看服务端当前受理的实际签字、考位与预留情况。"""
    service, _ = _assessment(entry_id)
    payload, message = service.verify(entry_id)
    if payload is None:
        raise HTTPException(status_code=404, detail=message)
    return payload


@router.get("/review/{entry_id}/credential", response_model=dict)
def review_credential(entry_id: int) -> dict[str, Any]:
    """评级申报视角：查服务端实际受理的签字，缺项时可保留原案继续办。"""
    service = require_service("review")
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"申报材料 {entry_id} 不存在或已归档")
    payload, message = service.verify(entry_id)
    if payload is None:
        raise HTTPException(status_code=404, detail=message)
    payload["缺项"] = payload.get("缺项") or []
    payload["可保留原案"] = not payload.get("完整")
    return payload

