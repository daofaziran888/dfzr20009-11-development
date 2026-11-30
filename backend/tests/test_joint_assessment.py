"""联合考评签字权限测试：授权范围、两份签字、考位预留、撤权时序与历史留档。"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import AUX_ROWS, SEED_ROWS
from app.services import joint_engine
from app.store import store

client = TestClient(app)

ASSESSMENT = 6  # 木雕浮雕实操考评 / 吴小雕
APPRENTICE = 6


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_joint.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in {**SEED_ROWS, **AUX_ROWS}.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.active.set(None)
    store.__init__()
    yield


def sign_practical(judge_no="JUDGE-B", judge_name="乙评委", score="90", at="2026-11-25T09:00:00", assessment=ASSESSMENT):
    return client.post(
        f"/api/assessment/{assessment}/sign/practical",
        json={"judge_no": judge_no, "judge_name": judge_name, "score": score, "occurred_at": at},
    )


def sign_daily(master="周木雕", score="88", at="2026-11-24T09:00:00", assessment=ASSESSMENT):
    return client.post(
        f"/api/assessment/{assessment}/sign/daily",
        json={"master_name": master, "score": score, "occurred_at": at},
    )


def aggregate(at="2026-11-26T09:00:00", assessment=ASSESSMENT):
    return client.post(f"/api/assessment/{assessment}/aggregate", json={"occurred_at": at})


def credential(assessment=ASSESSMENT):
    return client.get(f"/api/assessment/{assessment}/credential").json()


def sheet_by(judge_no):
    return next((s for s in store.rows("sign_sheet") if s.get("评委编号") == judge_no), None)


# ---------------------------------------------------------------------------
# 1. 授权：外聘评委只能签授权内学员的实操分
# ---------------------------------------------------------------------------

def test_external_judge_without_authorization_is_rejected_at_aggregation():
    resp = sign_practical(judge_no="JUDGE-C", judge_name="丙评委")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True  # 签单受理留档
    assert "未获" in body["message"]

    aggregate()
    sheet = sheet_by("JUDGE-C")
    assert sheet["status"] == "已拒收"
    assert "没有可核验的外聘评委授权" in sheet["决定原因"]
    assert credential()["实操分"] is None


def test_judge_can_only_sign_authorized_apprentice():
    # 乙只被授权 6 号学员；对 1 号学员（王小明）签字不受理
    resp = sign_practical(judge_no="JUDGE-B", judge_name="乙评委", assessment=1)
    assert resp.status_code == 200
    aggregate(assessment=1)
    assert sheet_by("JUDGE-B")["status"] == "已拒收"


def test_authorization_created_after_signature_does_not_cover_it():
    resp = sign_practical(judge_no="JUDGE-C", judge_name="丙评委", at="2026-11-25T09:00:00")
    assert resp.json()["ok"] is True
    grant = client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-C", "judge_name": "丙评委", "occurred_at": "2026-11-25T10:00:00"},
    })
    assert grant.status_code == 200
    aggregate()
    sheet = sheet_by("JUDGE-C")
    assert sheet["status"] == "已拒收"
    assert "授权" in sheet["决定原因"]


def test_external_judge_cannot_grant_daily_part_authorization():
    resp = client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-C", "judge_name": "丙评委", "part": "平时分"},
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "只能签实操分" in resp.json()["message"]


def test_external_judge_cannot_sign_daily_score():
    resp = client.post("/api/assessment/6/sign/daily", json={
        "master_name": "乙评委", "judge_no": "JUDGE-B", "score": "95",
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "不能改动指导师傅" in resp.json()["message"]


def test_non_current_master_daily_signature_is_rejected():
    # 郑木匠是原师傅，换成周木雕后不能再签平时分
    resp = sign_daily(master="郑木匠")
    assert resp.status_code == 200
    assert "不是学员当前指导师傅" in resp.json()["message"]
    aggregate()
    assert sheet_by("") is None or True
    daily = [s for s in store.rows("sign_sheet") if s["部分"] == "平时分"][0]
    assert daily["status"] == "已拒收"


# ---------------------------------------------------------------------------
# 2. 完整凭据：两部分签字齐全才可用于评级
# ---------------------------------------------------------------------------

def test_credential_incomplete_until_both_parts_signed():
    sign_practical()
    aggregate()
    status = credential()
    assert status["完整"] is False
    assert any("平时分" in item for item in status["缺项"])
    assert status["平时分"] is None

    sign_daily()
    aggregate()
    status = credential()
    assert status["完整"] is True
    assert status["缺项"] == []
    assert status["实操分"]["签字人"] == "乙评委"
    assert status["平时分"]["签字人"] == "周木雕"


def test_assessment_cannot_be_confirmed_without_complete_signatures():
    sign_practical()
    aggregate()
    resp = client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "联合考评签字不完整" in resp.json()["message"]
    assert store.find("assessment", 6)["status"] == "待确认"


def test_review_requires_full_credential_then_consumes_it():
    sign_daily()
    sign_practical()
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    confirm = client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    assert confirm.json()["ok"] is True
    assert store.find("assessment", 6)["result"] == "pass"

    resp = client.post("/api/review/6/actions", json={"action": "提交申报"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    snapshot = store.find("review", 6)["联合考评凭据"]
    assert snapshot["完整"] is True
    assert snapshot["实操分"]["签字人"] == "乙评委"
    assert snapshot["平时分"]["签字人"] == "周木雕"
    assert store.find("joint_credential", 1)["status"] == "已消费"


def test_review_without_credential_keeps_original_case():
    sign_daily()
    aggregate()
    resp = client.post("/api/review/6/actions", json={"action": "提交申报"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "缺项" in resp.json()["message"] or "没有已通过" in resp.json()["message"]
    review = store.find("review", 6)
    assert review["status"] == "草稿"  # 原案保留
    assert review["联合考评凭据"] is None if "联合考评凭据" in review else True

    # 补签后可以沿用原申报继续办理
    sign_practical()
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    retry = client.post("/api/review/6/actions", json={"action": "提交申报"})
    assert retry.json()["ok"] is True


def test_review_verify_shows_server_received_signatures_and_missing_parts():
    sign_daily()
    aggregate()
    view = client.get("/api/review/6/credential").json()
    assert view["完整"] is False
    assert view["可保留原案"] is True
    assert any("平时分" == item["部分"] for item in view["受理签字"])
    assert all(item["部分"] != "实操分" for item in view["受理签字"])


# ---------------------------------------------------------------------------
# 3. 撤权时序
# ---------------------------------------------------------------------------

def test_sign_and_revoke_in_same_aggregation_window_revocation_wins():
    """甲签字后汇总窗口同时收到甲的签字和撤权：撤权优先，甲签单不受理。"""
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-20T09:00:00")
    # 甲在 2026-11-20T10:00 撤权，汇总窗口也在同一时刻收到撤权
    revoke = client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00", "reason": "评审组调整"},
    })
    assert revoke.status_code == 200
    assert revoke.json()["ok"] is True
    aggregate(at="2026-11-20T10:00:00")

    sheet = sheet_by("JUDGE-A")
    assert sheet["status"] in ("已拒收", "已失效")
    assert credential()["实操分"] is None
    # 历史仍能看到甲当时签过
    assert any(event.get("签字人") == "甲评委" for event in store.find("joint_credential", 1)["历史"])


def test_signature_before_revocation_stays_in_history_but_cannot_back_review():
    # 甲签于撤权（11-20）之前，凭据汇总于撤权之前
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-19T09:00:00")
    aggregate(at="2026-11-19T12:00:00")
    assert credential()["实操分"]["签字人"] == "甲评委"
    # 撤权生效（默认时间=现在），已汇总的签字失效
    revoke = client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    assert revoke.json()["ok"] is True
    status = credential()
    assert status["完整"] is False
    assert any("撤回" in item for item in status["缺项"])
    assert sheet_by("JUDGE-A")["status"] == "已失效"
    # 历史签字与分数仍可回查
    assert sheet_by("JUDGE-A")["分数"] == "90"


def test_signature_after_revocation_time_is_rejected():
    # 甲在 11-20 撤权之后才补签（11-21），签字时授权已经不在
    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    resp = sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-21T09:00:00")
    assert resp.json()["ok"] is True
    assert "未获" in resp.json()["message"]
    aggregate(at="2026-11-22T09:00:00")
    sheet = sheet_by("JUDGE-A")
    assert sheet["status"] == "已拒收"
    assert "没有可核验" in sheet["决定原因"]
    assert sheet["授权状态"] == "无有效授权"
    assert credential()["实操分"] is None


def test_signature_arrives_with_revocation_in_same_batch_is_rejected_by_revocation_time():
    # 签字发生在撤权时刻之后，即使签单先到、撤权后到，汇总窗口仍以撤权为准
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-20T10:30:00")
    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    aggregate(at="2026-11-20T11:00:00")
    sheet = sheet_by("JUDGE-A")
    assert sheet["status"] == "已拒收"
    assert "撤回" in sheet["决定原因"]


def test_restart_and_release_after_revocation_before_aggregation():
    """在甲已签凭据尚未汇总时撤权，再拿乙的材料去同一考位登记。"""
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-19T09:00:00")
    reserved = sheet_by("JUDGE-A")["预留凭据"]["编号"]
    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    # 撤权时在途凭据尚未汇总，不立即释放；汇总窗口裁决甲无效并释放考位
    aggregate(at="2026-11-21T09:00:00")
    seat = store.rows("assessment_seat")[0]
    assert seat["占用签单"] is None
    released = [r for r in seat["预留记录"] if r["编号"] == reserved][0]
    assert released["状态"] == "已释放"

    # 乙接续：拿乙的材料去同一考位登记
    sign_practical(judge_no="JUDGE-B", judge_name="乙评委", at="2026-11-22T09:00:00")
    assert sheet_by("JUDGE-B")["预留凭据"]["状态"] == "预留中"
    assert store.rows("assessment_seat")[0]["占用签单"] == sheet_by("JUDGE-B")["id"]


# ---------------------------------------------------------------------------
# 4. 考位与开考
# ---------------------------------------------------------------------------

def test_only_one_seat_and_second_practical_goes_to_waitlist():
    first = sign_practical(judge_no="JUDGE-B", judge_name="乙评委", at="2026-11-25T09:00:00")
    assert "剩余 0 席" in first.json()["message"]
    # 甲在授权有效期内（用新授权模拟第二位在资格内的评委）
    grant = client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-D", "judge_name": "丁评委", "occurred_at": "2026-11-01T09:00:00"},
    })
    assert grant.json()["ok"] is True
    second = sign_practical(judge_no="JUDGE-D", judge_name="丁评委", at="2026-11-26T09:00:00")
    assert second.json()["ok"] is True
    assert "候补" in second.json()["message"]
    assert sheet_by("JUDGE-D")["预留凭据"] is None


def test_start_exam_uses_selected_sheet_and_releases_loser_reservation():
    client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-D", "judge_name": "丁评委", "occurred_at": "2026-11-01T09:00:00"},
    })
    sign_practical(judge_no="JUDGE-B", judge_name="乙评委", at="2026-11-25T09:00:00")
    sign_practical(judge_no="JUDGE-D", judge_name="丁评委", at="2026-11-26T09:00:00")
    aggregate(at="2026-11-27T09:00:00")

    seat = store.rows("assessment_seat")[0]
    holder = sheet_by("JUDGE-B")
    assert seat["占用签单"] == holder["id"]

    # 改用丁的签单开考：乙的预留应在开考时刻释放
    resp = client.post("/api/assessment/6/start", json={
        "sheet_id": sheet_by("JUDGE-D")["id"], "occurred_at": "2026-11-28T09:00:00",
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    seat = store.rows("assessment_seat")[0]
    assert seat["开考签单"] == sheet_by("JUDGE-D")["id"]
    assert sheet_by("JUDGE-B")["status"] == "已落选"
    released = sheet_by("JUDGE-B")["预留凭据"]
    assert released["状态"] == "已释放"
    assert released["释放时间"] == "2026-11-28T09:00:00"
    assert "开考落选" in released["释放原因"]


def test_start_exam_records_which_sheet_was_used():
    sign_practical()
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    entry = store.find("assessment", 6)
    assert entry["实际开考签单"] == sheet_by("JUDGE-B")["id"]
    assert entry["开考签单评委"] == "JUDGE-B"


def test_signature_history_keeps_authorization_state_at_each_event():
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-19T09:00:00")
    aggregate(at="2026-11-19T12:00:00")
    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    history = store.find("joint_credential", 1)["历史"]
    submit = next(e for e in history if e["事件"] == "提交实操签字")
    assert submit["授权状态"] == "授权有效"
    revoke_event = next(e for e in history if e["事件"] == "授权撤回")
    assert revoke_event["判定"] == "失效"


# ---------------------------------------------------------------------------
# 5. 历史快照与可回查
# ---------------------------------------------------------------------------

def test_consumed_credential_snapshot_survives_later_revocation_and_master_change():
    sign_daily()
    sign_practical()
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    assert client.post("/api/review/6/actions", json={"action": "提交申报"}).json()["ok"] is True

    # 之后撤权乙、换师傅
    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-B", "occurred_at": "2026-12-01T09:00:00"},
    })
    with store.edit("apprentice"):
        store.find("apprentice", APPRENTICE)["指导师傅"] = "新师傅"

    snapshot = store.find("review", 6)["联合考评凭据"]
    assert snapshot["实操分"]["签字人"] == "乙评委"
    assert snapshot["实操分"]["分数"] == "90"
    assert snapshot["平时分"]["签字人"] == "周木雕"
    assert snapshot["平时分"]["分数"] == "88"
    assert snapshot["完整"] is True

    # 当前凭据已因撤权失效，但历史快照不被改写
    assert credential()["完整"] is False
    assert client.get("/api/review/6/credential").json()["已消费凭据"]["实操分"]["分数"] == "90"


# ---------------------------------------------------------------------------
# 6. 输入校验与重复签字
# ---------------------------------------------------------------------------

def test_score_must_be_numeric_in_range():
    for bad in ("优秀", "-1", "101"):
        resp = sign_practical(score=bad)
        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        assert "分数" in resp.json()["message"]
    assert store.rows("sign_sheet") == []


def test_same_judge_cannot_double_sign_same_round():
    first = sign_practical(judge_no="JUDGE-B", judge_name="乙评委")
    assert first.json()["ok"] is True
    second = sign_practical(judge_no="JUDGE-B", judge_name="乙评委", score="95")
    assert second.json()["ok"] is True
    assert "不能重复签字" in second.json()["message"]
    assert len(store.rows("sign_sheet")) == 1


def test_confirm_sets_result_and_scores_from_credential():
    sign_daily(score="70")
    sign_practical(score="65")
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    resp = client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    assert resp.json()["ok"] is True
    entry = store.find("assessment", 6)
    assert entry["result"] == "pass"
    assert entry["评分结果"] == "实操65分/平时70分"
    assert entry["联合考评分"] == {"实操分": "65", "平时分": "70"}


def test_confirm_marks_fail_when_a_part_below_sixty():
    sign_daily(score="55")
    sign_practical(score="90")
    aggregate()
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-27T09:00:00"})
    client.post("/api/assessment/6/actions", json={"action": "确认考评"})
    assert store.find("assessment", 6)["result"] == "fail"


def test_unauthorized_attempt_does_not_block_later_authorized_signature():
    first = sign_practical(judge_no="JUDGE-C", judge_name="丙评委", at="2026-11-05T09:00:00")
    assert "未获" in first.json()["message"]
    grant = client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-C", "judge_name": "丙评委", "occurred_at": "2026-11-05T10:00:00"},
    })
    assert grant.json()["ok"] is True
    second = sign_practical(judge_no="JUDGE-C", judge_name="丙评委", score="93", at="2026-11-05T11:00:00")
    assert second.json()["ok"] is True
    assert "不能重复签字" not in second.json()["message"]
    aggregate(at="2026-11-06T09:00:00")
    sheets = [s for s in store.rows("sign_sheet") if s["评委编号"] == "JUDGE-C"]
    assert [s["status"] for s in sheets] == ["已拒收", "已受理"]
    assert credential()["实操分"]["分数"] == "93"


def test_cannot_sign_for_unconfirmed_apprentice():
    # 5 号学员林小漆仍是草稿
    resp = sign_practical(judge_no="JUDGE-B", judge_name="乙评委", assessment=5)
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "须先确认授徒档案" in resp.json()["message"]
    assert store.rows("sign_sheet") == []


def test_later_aggregation_does_not_displace_accepted_seat_holder():
    """已受理的占位签单继续持有考位，后到的汇总不能把它挤掉。"""
    sign_practical(judge_no="JUDGE-B", judge_name="乙评委", at="2026-11-25T09:00:00")
    aggregate(at="2026-11-26T09:00:00")
    holder = sheet_by("JUDGE-B")
    assert store.rows("assessment_seat")[0]["占用签单"] == holder["id"]

    client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-D", "judge_name": "丁评委", "occurred_at": "2026-11-01T09:00:00"},
    })
    sign_practical(judge_no="JUDGE-D", judge_name="丁评委", score="77", at="2026-11-26T10:00:00")
    aggregate(at="2026-11-27T09:00:00")

    seat = store.rows("assessment_seat")[0]
    assert seat["占用签单"] == holder["id"]
    assert holder["预留凭据"]["状态"] == "预留中"
    assert sheet_by("JUDGE-D")["status"] == "候补"
    # 凭据仍以占位的乙为准
    assert credential()["实操分"]["签字人"] == "乙评委"
    assert credential()["实操分"]["分数"] == "90"


def test_explicit_start_on_waitlisted_sheet_releases_holders_reservation():
    sign_practical(judge_no="JUDGE-B", judge_name="乙评委", at="2026-11-25T09:00:00")
    client.post("/api/assessment/6/authorizations", json={
        "values": {"judge_no": "JUDGE-D", "judge_name": "丁评委", "occurred_at": "2026-11-01T09:00:00"},
    })
    sign_practical(judge_no="JUDGE-D", judge_name="丁评委", score="77", at="2026-11-26T09:00:00")
    aggregate(at="2026-11-27T09:00:00")
    holder = sheet_by("JUDGE-B")
    waitlisted = sheet_by("JUDGE-D")
    assert holder["预留凭据"]["状态"] == "预留中"

    resp = client.post("/api/assessment/6/start", json={
        "sheet_id": waitlisted["id"], "occurred_at": "2026-11-28T09:00:00",
    })
    assert resp.json()["ok"] is True
    holder = sheet_by("JUDGE-B")
    waitlisted = sheet_by("JUDGE-D")
    assert holder["status"] == "已落选"
    assert holder["预留凭据"]["状态"] == "已释放"
    assert waitlisted["status"] == "已采用"
    assert store.rows("assessment_seat")[0]["开考签单"] == waitlisted["id"]


def test_revoking_adopted_judge_reopens_seat_and_allows_resign():
    """已开考签单因撤权作废：考位重新打开，乙可以补签同一学员。"""
    sign_daily()
    sign_practical(judge_no="JUDGE-A", judge_name="甲评委", at="2026-11-19T09:00:00")
    aggregate(at="2026-11-19T12:00:00")
    client.post("/api/assessment/6/start", json={"occurred_at": "2026-11-19T13:00:00"})
    assert client.post("/api/assessment/6/actions", json={"action": "确认考评"}).json()["ok"] is True
    assert client.post("/api/review/6/actions", json={"action": "提交申报"}).json()["ok"] is True

    client.post("/api/assessment/6/authorizations/revoke", json={
        "values": {"judge_no": "JUDGE-A", "occurred_at": "2026-11-20T10:00:00"},
    })
    seat = store.rows("assessment_seat")[0]
    assert seat["status"] == "空闲"
    assert seat["占用签单"] is None
    assert seat["开考历史"][0]["签单ID"] == sheet_by("JUDGE-A")["id"]
    assert sheet_by("JUDGE-A")["status"] == "已失效"
    assert credential()["完整"] is False

    # 乙补签同一学员，重新占位汇总
    resp = sign_practical(judge_no="JUDGE-B", judge_name="乙评委", score="93", at="2026-11-21T09:00:00")
    assert resp.json()["ok"] is True
    assert "预留凭据" in resp.json()["message"]
    aggregate(at="2026-11-22T09:00:00")
    status = credential()
    assert status["完整"] is True
    assert status["实操分"]["签字人"] == "乙评委"
    assert status["实操分"]["分数"] == "93"

    # 旧申报快照不被改写
    snapshot = store.find("review", 6)["联合考评凭据"]
    assert snapshot["实操分"]["签字人"] == "甲评委"
    assert snapshot["实操分"]["分数"] == "90"


def test_ledger_endpoint_exposes_auxiliary_records():
    sign_practical()
    aggregate()
    ledger = client.get("/api/runtime/ledger").json()
    assert ledger["sign_sheet"][0]["评委编号"] == "JUDGE-B"
    assert ledger["joint_credential"][0]["assessment_id"] == ASSESSMENT
    assert ledger["assessment_seat"][0]["status"] == "已预留"
    assert any(a["评委编号"] == "JUDGE-A" for a in ledger["judge_authorization"])


def test_auxiliary_modules_do_not_change_overview_or_health_counts():
    assert client.get("/api/health").json()["modules"] == 18
    overview = client.get("/api/overview").json()
    assert len(overview["modules"]) == 18
    assert all(row["name"] not in ("judge_authorization", "joint_credential") for row in overview["modules"])
