"""D51 — import Process Map Studio's step file (`workbench-steps.csv`) and flag judgment steps.

Uses a fictional three-stage step file (`fixtures/meridian_workbench_steps.csv`: UTF-8 with a BOM,
the 13 columns Process Map Studio writes today) plus in-test variants (15 columns with Stage and
Stage order, a renamed step, a malformed code, another engagement key). No AI calls.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from sqlalchemy import func, select

from app.models import Process, ProcessStep, TaskAIScore, TaskLink
from tests.test_compass_handoff import _engagement_with_org, _import, _seed_tasks
from tests.test_engagements_api import EXPECTED, _make_engagement, _upload_pax

FIXTURE = Path(__file__).parent / "fixtures" / "meridian_workbench_steps.csv"
STAGES = ["VS-02 Request & Book", "VS-02 Accept & Secure", "VS-02 Build & Load"]


def _rows(content: bytes = None):
    text = (content or FIXTURE.read_bytes()).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def _to_bytes(rows) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return ("﻿" + out.getvalue()).encode("utf-8")


def _with_stage_columns(stage_of: dict, order_of: dict) -> bytes:
    """The 15-column file: Stage + Stage order appended at the end."""
    rows = _rows()
    out = [rows[0] + ["Stage", "Stage order"]]
    for r in rows[1:]:
        out.append(r + [stage_of[r[7]], str(order_of[stage_of[r[7]]])])
    return _to_bytes(out)


async def _upload(api_client, eng_id, content: bytes, apply=True, name="workbench-steps.csv"):
    return await api_client.post(
        "/api/v1/workflows/import-steps", params={"engagement_id": eng_id, "apply": apply},
        files={"file": (name, content, "text/csv")})


async def _engagement(api_client):
    c = await api_client.post("/api/v1/engagements/clients", json={"name": "Meridian (fictional)"})
    e = await api_client.post("/api/v1/engagements", json={"client_id": c.json()["id"], "name": "M"})
    return e.json()["id"]


async def _snapshot(session, eng_id):
    """Everything an import could change, as plain data (for 'second import changes nothing')."""
    session.expire_all()
    procs = list(await session.scalars(select(Process).where(Process.engagement_id == eng_id)
                                       .order_by(Process.name)))
    out = []
    for p in procs:
        steps = list(await session.scalars(select(ProcessStep).where(ProcessStep.process_id == p.id)
                                           .order_by(ProcessStep.seq)))
        out.append((p.id, p.name, p.value_stream, p.pms_stage, p.pms_stage_order,
                    [(s.id, s.seq, s.name, s.pms_step_id, s.pms_kind, s.pms_lane_role,
                      s.pms_compass_role, s.pms_phase, s.pms_work_type, s.pms_rule_or_judgment,
                      s.pms_work_min, s.pms_wait_min, s.pms_system_of_record, s.pms_in_latest_map)
                     for s in steps]))
    return out


async def _processes(api_client, eng_id):
    return {p["name"]: p for p in (await api_client.get(
        "/api/v1/workflows", params={"engagement_id": eng_id})).json()}


async def _steps(api_client, process_id):
    return (await api_client.get(f"/api/v1/workflows/{process_id}/steps")).json()["steps"]


# ── Acceptance: a three-stage file creates three processes with ordered, coded steps ──
async def test_three_stage_file_creates_three_processes_with_ordered_coded_steps(api_client):
    eng_id = await _engagement(api_client)
    r = await _upload(api_client, eng_id, FIXTURE.read_bytes())
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["applied"] is True and rep["rows_read"] == 7 and rep["skipped"] == []
    assert rep["totals"]["processes_created"] == 3 and rep["totals"]["steps_added"] == 7
    assert rep["has_stage_columns"] is False
    assert any("Phase was used as a stage" in n for n in rep["notes"])
    procs = await _processes(api_client, eng_id)
    assert list(procs) == STAGES  # created in stage order
    assert all(p["value_stream"] == "VS-02" for p in procs.values())
    assert [procs[n]["pms_stage_order"] for n in STAGES] == [1, 2, 3]
    assert procs["VS-02 Accept & Secure"]["pms_stage"] == "Accept & Secure"
    steps = await _steps(api_client, procs["VS-02 Accept & Secure"]["id"])
    assert [(s["seq"], s["pms_step_id"], s["name"]) for s in steps] == [
        (1, "S-03", "Confirm fatigue limits"), (2, "S-04", "Decide on overtime vs agency"),
        (3, "S-05", "Approve agency spend")]
    ref = steps[1]["pms_ref"]
    assert ref == {"kind": "Decision", "lane_role": "Hub Duty Controller", "compass_role": "RL-004",
                   "phase": "Accept & Secure", "work_type": "Complicated",
                   "rule_or_judgment": "judgment", "work_min": 12.0, "wait_min": 60.0,
                   "system_of_record": "none: paper or memory", "in_latest_map": True,
                   "judgment_reason": "Step S-04 is marked Judgment in Process Map Studio"}
    assert steps[0]["pms_ref"]["judgment_reason"] is None  # a rule step
    build = await _steps(api_client, procs["VS-02 Build & Load"]["id"])
    assert build[0]["pms_ref"]["judgment_reason"] == "Step S-06 is work type Complex in Process Map Studio"


async def test_preview_writes_nothing_and_matches_the_apply(api_client, async_session):
    eng_id = await _engagement(api_client)
    before = await _snapshot(async_session, eng_id)
    pv = (await _upload(api_client, eng_id, FIXTURE.read_bytes(), apply=False)).json()
    assert pv["applied"] is False and await _snapshot(async_session, eng_id) == before == []
    assert [p["name"] for p in pv["processes"]] == STAGES
    assert all(p["action"] == "create" for p in pv["processes"])
    ap = (await _upload(api_client, eng_id, FIXTURE.read_bytes())).json()
    assert pv["totals"] == ap["totals"] and pv["processes"] == ap["processes"]


# ── Acceptance: a second import changes nothing ───────────────────────────────
async def test_second_import_changes_nothing(api_client, async_session):
    eng_id = await _engagement(api_client)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    first = await _snapshot(async_session, eng_id)
    rep = (await _upload(api_client, eng_id, FIXTURE.read_bytes())).json()
    assert rep["changed"] is False and not any(rep["totals"].values())
    assert all(p["action"] == "update" and p["changes"] == [] for p in rep["processes"])
    assert await _snapshot(async_session, eng_id) == first


# ── Acceptance: renaming a step in the file renames it here and keeps its tasks ──
async def test_rename_in_file_renames_step_and_keeps_tasks(api_client, async_session):
    eng_id, ds_id = await _engagement_with_org(api_client)
    tasks = await _seed_tasks(async_session, ds_id)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    proc = (await _processes(api_client, eng_id))["VS-02 Accept & Secure"]
    s4 = next(s for s in await _steps(api_client, proc["id"]) if s["pms_step_id"] == "S-04")
    tids = [tasks["super_auto"].id, tasks["acct_aug"].id]
    await api_client.post(f"/api/v1/workflows/steps/{s4['id']}/map-tasks", json={"task_ids": tids})

    rows = _rows()
    for r in rows:
        if r[2] == "S-04":
            r[3] = "Choose overtime or agency cover"
    pv = (await _upload(api_client, eng_id, _to_bytes(rows), apply=False)).json()
    assert pv["totals"]["steps_renamed"] == 1
    assert any("Rename step S-04" in c and "mapped tasks stay" in c
               for p in pv["processes"] for c in p["changes"])
    await _upload(api_client, eng_id, _to_bytes(rows))
    after = next(s for s in await _steps(api_client, proc["id"]) if s["pms_step_id"] == "S-04")
    assert after["id"] == s4["id"] and after["name"] == "Choose overtime or agency cover"
    assert sorted(after["linked_task_ids"]) == sorted(tids)


# ── Acceptance: a malformed code is reported (and the rest imports) ───────────
async def test_malformed_code_is_reported_and_skipped(api_client):
    eng_id = await _engagement(api_client)
    rows = _rows()
    rows[2][2] = "S04"          # missing dash
    rows[5][2] = "X-05"         # wrong prefix
    rep = (await _upload(api_client, eng_id, _to_bytes(rows))).json()
    assert rep["rows_read"] == 5 and len(rep["skipped"]) == 2
    assert "Row 3" in rep["skipped"][0] and "\"S04\"" in rep["skipped"][0] and "S-04" in rep["skipped"][0]
    assert "X-05" in rep["skipped"][1]
    procs = await _processes(api_client, eng_id)
    codes = [s["pms_step_id"] for n in procs for s in await _steps(api_client, procs[n]["id"])]
    assert "S04" not in codes and "X-05" not in codes and len(codes) == 5


async def test_file_without_the_required_columns_is_refused_in_plain_language(api_client, async_session):
    eng_id = await _engagement(api_client)
    for bad in (b"Name,Job Title\nA,B\n", b"", b"\xff\xfe\x00garbage"):
        r = await _upload(api_client, eng_id, bad)
        assert r.status_code == 422 and r.json()["detail"]
    r = await _upload(api_client, eng_id, b"Name,Job Title\nA,B\n")
    assert "Step code" in r.json()["detail"] and "Process Map Studio" in r.json()["detail"]
    assert await _snapshot(async_session, eng_id) == []
    assert (await _upload(api_client, "nope", FIXTURE.read_bytes())).status_code == 404


# ── Acceptance: no Stage columns -> stages from Phase, in order of first appearance ──
async def test_stages_from_phase_in_order_of_first_appearance(api_client):
    eng_id = await _engagement(api_client)
    rows = _rows()
    body = rows[1:]
    # Put Build & Load first in the file: it must become stage 1 now.
    reordered = [rows[0]] + [r for r in body if r[7] == "Build & Load"] + \
        [r for r in body if r[7] != "Build & Load"]
    await _upload(api_client, eng_id, _to_bytes(reordered))
    procs = await _processes(api_client, eng_id)
    assert procs["VS-02 Build & Load"]["pms_stage_order"] == 1
    assert procs["VS-02 Request & Book"]["pms_stage_order"] == 2
    assert procs["VS-02 Accept & Secure"]["pms_stage_order"] == 3


async def test_fifteen_column_file_uses_stage_and_stage_order(api_client):
    eng_id = await _engagement(api_client)
    stage_of = {"Request & Book": "Book", "Accept & Secure": "Accept & Secure",
                "Build & Load": "Accept & Secure"}   # two phases inside one stage
    content = _with_stage_columns(stage_of, {"Book": 2, "Accept & Secure": 1})
    rep = (await _upload(api_client, eng_id, content)).json()
    assert rep["has_stage_columns"] is True
    procs = await _processes(api_client, eng_id)
    assert set(procs) == {"VS-02 Book", "VS-02 Accept & Secure"}
    assert procs["VS-02 Accept & Secure"]["pms_stage_order"] == 1
    assert procs["VS-02 Book"]["pms_stage_order"] == 2
    steps = await _steps(api_client, procs["VS-02 Accept & Secure"]["id"])
    assert [s["pms_step_id"] for s in steps] == ["S-03", "S-04", "S-05", "S-06", "S-07"]
    assert steps[3]["pms_ref"]["phase"] == "Build & Load"  # phase kept as reference


# ── Re-import: new code at its position; dropped step stays, marked; key flagged ──
async def test_reimport_inserts_new_code_and_marks_dropped_step(api_client, async_session):
    eng_id, ds_id = await _engagement_with_org(api_client)
    tasks = await _seed_tasks(async_session, ds_id)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    proc = (await _processes(api_client, eng_id))["VS-02 Accept & Secure"]
    s5 = next(s for s in await _steps(api_client, proc["id"]) if s["pms_step_id"] == "S-05")
    await api_client.post(f"/api/v1/workflows/steps/{s5['id']}/map-tasks",
                          json={"task_ids": [tasks["fin_auto"].id]})
    # A hand-typed step (no code) inside the imported process must be left alone.
    hand = (await api_client.post(f"/api/v1/workflows/{proc['id']}/steps",
                                  json={"name": "Hand-typed check"})).json()

    rows = _rows()
    new_row = list(rows[3]); new_row[2] = "S-08"; new_row[3] = "Notify crew"
    rows = [r for r in rows if r[2] != "S-05"]           # S-05 dropped from the map
    rows.insert(4, new_row)                             # S-08 between S-03 and S-04
    rep = (await _upload(api_client, eng_id, _to_bytes(rows))).json()
    assert rep["totals"]["steps_added"] == 1 and rep["totals"]["steps_not_in_latest_map"] == 1
    assert any("S-05" in s and "not in the latest map" in s and "mapped tasks stay" in s
               for s in rep["stale"])
    steps = await _steps(api_client, proc["id"])
    assert [(s["pms_step_id"], s["name"]) for s in steps] == [
        ("S-03", "Confirm fatigue limits"), ("S-08", "Notify crew"),
        ("S-04", "Decide on overtime vs agency"), ("S-05", "Approve agency spend"),
        (None, "Hand-typed check")]
    assert [s["seq"] for s in steps] == [1, 2, 3, 4, 5]
    s5_after = next(s for s in steps if s["pms_step_id"] == "S-05")
    assert s5_after["pms_ref"]["in_latest_map"] is False
    assert s5_after["linked_task_ids"] == [tasks["fin_auto"].id]   # tasks stay mapped
    assert next(s for s in steps if s["id"] == hand["id"])["pms_ref"] is None
    # The step comes back in a later file -> unmarked again.
    rep = (await _upload(api_client, eng_id, FIXTURE.read_bytes())).json()
    assert rep["totals"]["steps_back_in_map"] == 1
    s5_back = next(s for s in await _steps(api_client, proc["id"]) if s["pms_step_id"] == "S-05")
    assert s5_back["pms_ref"]["in_latest_map"] is True


async def test_other_engagement_key_is_flagged_not_blocked(api_client):
    eng_id, _ = await _engagement_with_org(api_client)
    await _import(api_client, eng_id)                     # engagement key MERIDIAN
    rows = _rows()
    for r in rows[1:]:
        r[0] = "ORION"
    rep = (await _upload(api_client, eng_id, _to_bytes(rows))).json()
    assert rep["applied"] is True and rep["totals"]["processes_created"] == 3
    assert any("ORION" in f and "MERIDIAN" in f for f in rep["flags"])
    same = (await _upload(api_client, eng_id, FIXTURE.read_bytes(), apply=False)).json()
    assert same["flags"] == []                            # matching key -> no flag


# ── W2: judgment steps placed in an automation zone ───────────────────────────
async def test_judgment_step_with_automation_task_is_flagged(api_client, async_session):
    eng_id, ds_id = await _engagement_with_org(api_client)
    tasks = await _seed_tasks(async_session, ds_id)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    procs = await _processes(api_client, eng_id)
    accept = {s["pms_step_id"]: s for s in await _steps(api_client, procs["VS-02 Accept & Secure"]["id"])}
    build = {s["pms_step_id"]: s for s in await _steps(api_client, procs["VS-02 Build & Load"]["id"])}
    m = lambda step, *keys: api_client.post(f"/api/v1/workflows/steps/{step['id']}/map-tasks",
                                            json={"task_ids": [tasks[k].id for k in keys]})
    await m(accept["S-04"], "super_auto", "acct_aug")   # judgment step: H2 task + H3 task
    await m(accept["S-03"], "cargo_auto")                # rule step: H1 task
    await m(build["S-06"], "fin_auto")                   # Complex step: H1 task

    board = (await api_client.get(f"/api/v1/workflows/{procs['VS-02 Accept & Secure']['id']}/board",
                                  params={"dataset_id": ds_id})).json()
    by_id = {t["id"]: t for s in board["steps"] for t in s["tasks"]}
    flag = by_id[tasks["super_auto"].id]["judgment_flag"]
    assert flag["message"] == ("This step is a judgment step in Process Map Studio: consider "
                               "augmentation, not automation.")
    assert "S-04" in flag["reason"] and "Judgment" in flag["reason"] and "H2" in flag["reason"]
    assert by_id[tasks["acct_aug"].id]["judgment_flag"] is None     # H3 is already augmentation
    assert by_id[tasks["cargo_auto"].id]["judgment_flag"] is None   # rule-based step: no flag
    assert all(t["judgment_flag"] is None for t in board["unmapped"])
    assert board["pms_stage"] == "Accept & Secure"
    b2 = (await api_client.get(f"/api/v1/workflows/{procs['VS-02 Build & Load']['id']}/board",
                               params={"dataset_id": ds_id})).json()
    fin = next(t for s in b2["steps"] for t in s["tasks"] if t["id"] == tasks["fin_auto"].id)
    assert "work type Complex" in fin["judgment_flag"]["reason"]
    # Same flag in the Validation Queue; it is a flag, never a block — scoring is unchanged.
    q = (await api_client.get("/api/v1/validation/queue", params={
        "dataset_id": ds_id, "include_reviewed": True})).json()
    qi = {i["task_id"]: i for i in q["items"] if i["kind"] == "ai_score"}
    assert "S-04" in qi[tasks["super_auto"].id]["judgment_flag"]["reason"]
    assert qi[tasks["cargo_auto"].id]["judgment_flag"] is None
    score = await async_session.scalar(select(TaskAIScore).where(
        TaskAIScore.task_id == tasks["super_auto"].id))
    assert (score.has_level, score.zone, score.review_state) == (2, "GREEN_LIGHT", "approved")
    # And in the workflow CSV export (appended column).
    rows = list(csv.DictReader(io.StringIO((await api_client.get("/api/v1/workflows/export.csv", params={
        "engagement_id": eng_id, "dataset_id": ds_id})).text)))
    by_text = {r["task_text"]: r for r in rows}
    assert by_text["Run month-end reconciliation workarounds"]["judgment_flag"].startswith("This step is")
    assert by_text["Compile weekly trade-lane volume report"]["judgment_flag"] == ""
    assert by_text["Run month-end reconciliation workarounds"]["pms_step_id"] == "S-04"


# ── Standalone + no side effects ──────────────────────────────────────────────
async def test_hand_typed_workflow_is_unchanged(api_client, async_session):
    eng_id, ds_id = await _engagement_with_org(api_client)
    tasks = await _seed_tasks(async_session, ds_id)
    pid = (await api_client.post("/api/v1/workflows", json={"engagement_id": eng_id, "name": "P"})).json()["id"]
    step = (await api_client.post(f"/api/v1/workflows/{pid}/steps",
                                  json={"name": "Judge", "pms_step_id": "S-04"})).json()
    await api_client.post(f"/api/v1/workflows/steps/{step['id']}/map-tasks",
                          json={"task_ids": [tasks["super_auto"].id]})
    board = (await api_client.get(f"/api/v1/workflows/{pid}/board", params={"dataset_id": ds_id})).json()
    assert board["pms_stage"] is None and board["steps"][0]["pms_ref"] is None
    assert all(t["judgment_flag"] is None for s in board["steps"] for t in s["tasks"])
    procs = (await api_client.get("/api/v1/workflows", params={"engagement_id": eng_id})).json()
    assert procs == [{"id": pid, "name": "P", "value_stream": None, "pms_stage": None,
                      "pms_stage_order": None}]
    header = (await api_client.get("/api/v1/workflows/export.csv", params={
        "engagement_id": eng_id, "dataset_id": ds_id})).text.splitlines()[0].split(",")
    assert header[:19] == ["process", "value_stream", "step_seq", "step_name", "task_text", "role",
                           "department", "human_agency_level", "has_level", "zone",
                           "ai_opportunity_level", "review_state", "source", "task_code",
                           "pms_step_id", "grade", "compass_role_ref", "compass_route",
                           "compass_cluster_ref"]  # earlier columns unmoved; judgment_flag appended
    assert header[19] == "judgment_flag"


async def test_pax_baseline_unchanged_by_a_step_import(api_client):
    _, eng_id = await _make_engagement(api_client)
    ds = await _upload_pax(api_client, eng_id)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    m = (await api_client.post("/api/v1/diagnostics/compute", params={"dataset_id": ds["id"]})).json()["metrics"]
    for k in ("total_employees", "total_managers", "manager_ratio_pct", "total_cost",
              "organizational_layers"):
        assert m[k] == EXPECTED[k], k


async def test_import_is_audited_and_deleting_engagement_removes_imported_steps(api_client, async_session):
    eng_id = await _engagement(api_client)
    await _upload(api_client, eng_id, FIXTURE.read_bytes(), apply=False)
    await _upload(api_client, eng_id, FIXTURE.read_bytes())
    events = json.dumps((await api_client.get("/api/v1/audit", params={"engagement_id": eng_id})).json())
    assert events.count("pms_steps_imported") == 1     # previews are not audited
    assert await async_session.scalar(select(func.count(ProcessStep.id))) == 7
    assert (await api_client.delete(f"/api/v1/engagements/{eng_id}")).status_code == 200
    assert await async_session.scalar(select(func.count(ProcessStep.id))) == 0


async def test_import_route_is_behind_the_login(anon_client):
    r = await anon_client.post("/api/v1/workflows/import-steps", params={"engagement_id": "x"},
                               files={"file": ("f.csv", FIXTURE.read_bytes(), "text/csv")})
    assert r.status_code == 401


def test_frontend_judgment_flag_mirrors_backend_wording():
    """The board re-derives the flag after a drag (no reload). Its wording and rule must stay
    identical to the server's, or the screen and the next reload would disagree."""
    from app.services.pms_import_service import AUTOMATION_BANDS, JUDGMENT_FLAG
    tsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "components"
           / "PmsImport.tsx").read_text(encoding="utf-8")
    assert f'"{JUDGMENT_FLAG}"' in tsx
    assert 'const AUTOMATION_BANDS = [' + ", ".join(f'"{b}"' for b in AUTOMATION_BANDS) + "]" in tsx
    assert "this task is at ${band} (automation)." in tsx
