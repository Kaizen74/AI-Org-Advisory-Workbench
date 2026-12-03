"""W3 + W4 (3 Dec 2026 cross-app scan) — readiness items in plain words; the unit ("country") in the
return file. Fixtures are the Capability Compass's current samples (fictional), copied from its
`docs/samples/countries/`: Arden, Belmar, Caldera — they carry `engagement.country`, readiness
items as {check, level, detail}, and `pilots[].stages`. No AI calls.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.compass_service import readiness_item, validate_packet

FIX = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}_compass_handoff.json").read_text(encoding="utf-8"))


def readiness_warning(packet: dict) -> str:
    _, warnings = validate_packet(packet)
    hits = [w for w in warnings if "NOT ready" in w]
    assert len(hits) == 1, warnings
    return hits[0]


# ── W3: plain-language readiness items ────────────────────────────────────────
def test_belmar_readiness_reads_as_sentences():
    w = readiness_warning(load("belmar"))
    assert ("Baseline version saved (Use “Save version” to freeze the baseline the scoreboard "
            "measures against) — required") in w
    assert "Direction known for most cells (100% of directions unknown)" in w
    assert "Direction known for most cells (100% of directions unknown) — required" not in w
    assert "{" not in w and "'check'" not in w and "level" not in w


def test_plain_string_items_read_exactly_as_before():
    p = load("belmar")
    p["readiness"]["open"] = ["Two cells unscored", "Baseline not saved"]
    assert readiness_warning(p) == ("Capability Compass marked this hand-off as NOT ready "
                                    "(Not ready to hand off): Two cells unscored; Baseline not saved. "
                                    "You can still import it.")


def test_no_open_item_is_silently_dropped():
    """Caldera has 7 open items; the old warning showed only the first 5."""
    p = load("caldera")
    w = readiness_warning(p)
    for item in p["readiness"]["open"]:
        assert item["check"] in w


@pytest.mark.parametrize("item,expected", [
    ({"check": "A", "level": "must", "detail": "d"}, "A (d) — required"),
    ({"check": "A", "level": "should", "detail": "d"}, "A (d)"),
    ({"check": "A", "level": "must"}, "A — required"),
    ({"check": "", "detail": "only detail"}, "only detail"),
    ("plain text", "plain text"),
])
def test_readiness_item_matches_org_modeling_wording(item, expected):
    assert readiness_item(item) == expected


async def test_stored_readiness_items_are_plain_too(api_client):
    r = await api_client.post("/api/v1/compass/apply", json={"packet": load("belmar")})
    st = (await api_client.get(f"/api/v1/compass/{r.json()['engagement_id']}")).json()
    assert st["readiness"]["ready"] is False
    assert any(o.endswith("— required") and o.startswith("Baseline version saved")
               for o in st["readiness"]["open"])
    assert not any("{" in o for o in st["readiness"]["open"])


# ── The three current samples import cleanly (pilots[].stages are accepted) ───
@pytest.mark.parametrize("name,key,country,roles", [
    ("arden", "MERIDIAN", "Arden", 12),
    ("belmar", "MERIDIANBE", "Belmar", 11),
    ("caldera", "MERIDIANCA", "Caldera", 11),
])
async def test_current_compass_samples_import(api_client, name, key, country, roles):
    p = load(name)
    pv = (await api_client.post("/api/v1/compass/preview", json={"packet": p})).json()
    assert pv["ok"] is True, pv["errors"]
    assert pv["engagement"]["key"] == key and pv["engagement"]["country"] == country
    assert len(pv["roles"]) == roles
    res = (await api_client.post("/api/v1/compass/apply", json={"packet": p})).json()
    st = (await api_client.get(f"/api/v1/compass/{res['engagement_id']}")).json()
    assert st["key"] == key and st["country"] == country and len(st["roles"]) == roles


# ── W4: the unit in the return file ───────────────────────────────────────────
async def _return(api_client, packet):
    res = (await api_client.post("/api/v1/compass/apply", json={"packet": packet})).json()
    eng = res["engagement_id"]
    pkt = (await api_client.get(f"/api/v1/compass/{eng}/return.json")).json()
    txt = (await api_client.get(f"/api/v1/compass/{eng}/return.txt")).text
    return eng, pkt, txt


async def test_belmar_return_names_its_country(api_client):
    _, pkt, txt = await _return(api_client, load("belmar"))
    assert pkt["country"] == "Belmar"
    assert list(pkt) == ["format", "format_version", "generated_at", "source_app", "engagement_key",
                         "country", "findings"]
    assert pkt["engagement_key"] == "MERIDIANBE"
    assert "Unit (country): Belmar" in txt


async def test_meridian_return_has_no_country_key(api_client):
    meridian = json.loads((FIX / "meridian_compass_handoff.json").read_text(encoding="utf-8"))
    _, pkt, txt = await _return(api_client, meridian)
    assert "country" not in pkt and "Unit (country)" not in txt


async def test_reimport_of_another_unit_is_warned_and_replaces_the_country(api_client):
    """Arden shares the MERIDIAN key with the whole-group packet: same engagement, new unit."""
    meridian = json.loads((FIX / "meridian_compass_handoff.json").read_text(encoding="utf-8"))
    eng, pkt, _ = await _return(api_client, meridian)
    assert "country" not in pkt
    pv = (await api_client.post("/api/v1/compass/preview",
                                json={"packet": load("arden"), "engagement_id": eng})).json()
    assert any("Arden" in w and "whole" in w.lower() for w in pv["warnings"])
    await api_client.post("/api/v1/compass/apply", json={"packet": load("arden"), "engagement_id": eng})
    pkt = (await api_client.get(f"/api/v1/compass/{eng}/return.json")).json()
    assert pkt["country"] == "Arden"


async def test_blank_country_is_treated_as_unknown(api_client):
    p = load("belmar")
    p["engagement"]["country"] = "   "
    _, pkt, _ = await _return(api_client, p)
    assert "country" not in pkt


async def test_return_deliverable_carries_the_country(api_client, tmp_path, monkeypatch):
    from app.services import deliverable_service
    monkeypatch.setattr(deliverable_service, "OUTPUT_DIR", tmp_path)
    res = (await api_client.post("/api/v1/compass/apply", json={"packet": load("belmar")})).json()
    gen = (await api_client.post("/api/v1/deliverables/generate", params={
        "engagement_id": res["engagement_id"], "type": "COMPASS_RETURN_JSON"})).json()
    assert json.loads(Path(gen["file_path"]).read_text(encoding="utf-8"))["country"] == "Belmar"


def test_return_header_satisfies_the_compass_reader_contract():
    """Mirrors the fields Capability Compass's normaliseReturn reads (app/js/compare.js):
    format == compass-return, version 1.x, at least one finding with a title, country a string."""
    from app.services import compass_return_service as crs
    result = {"packet": {"format": crs.FORMAT, "format_version": crs.FORMAT_VERSION,
                         "generated_at": "x", "source_app": crs.SOURCE_APP,
                         "engagement_key": "MERIDIANBE", "country": "Belmar",
                         "findings": [{"ref": "T-001", "kind": "task_disposition", "title": "t",
                                       "detail": "", "grade": "indicated", "figure": "",
                                       "relates_to": [], "source_note": ""}]},
              "meta": {"tasks_included": 1, "tasks_total": 1, "excluded_unreviewed": 0,
                       "excluded_unscored": 0, "roles_absent": [], "roles_unmatched": []}}
    data = json.loads(crs.to_json_bytes(result))
    assert data["format"] == "compass-return" and data["format_version"].startswith("1.")
    assert isinstance(data["country"], str) and data["findings"][0]["title"]


# ── Empty findings return: warned, never blocked (Eric, 3 Dec 2026) ──────────
async def _gen(api_client, eng_id, dtype, dataset_id=None):
    params = {"engagement_id": eng_id, "type": dtype}
    if dataset_id:
        params["dataset_id"] = dataset_id
    r = await api_client.post("/api/v1/deliverables/generate", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def test_empty_return_is_generated_with_a_warning(api_client, tmp_path, monkeypatch):
    from app.services import deliverable_service
    monkeypatch.setattr(deliverable_service, "OUTPUT_DIR", tmp_path)
    eng = (await api_client.post("/api/v1/compass/apply", json={"packet": load("belmar")})).json()["engagement_id"]
    for dtype in ("COMPASS_RETURN_JSON", "COMPASS_RETURN_TXT"):
        g = await _gen(api_client, eng, dtype)
        assert Path(g["file_path"]).exists()  # not blocked
        assert len(g["warnings"]) == 1
        w = g["warnings"][0]
        assert "no findings" in w and "Capability Compass will not accept" in w
        assert "org file" in w  # says WHY: nothing loaded yet
    data = json.loads(Path((await _gen(api_client, eng, "COMPASS_RETURN_JSON"))["file_path"]).read_text())
    assert list(data) == ["format", "format_version", "generated_at", "source_app", "engagement_key",
                          "country", "findings"]  # the agreed shape is untouched
    txt = (await api_client.get(f"/api/v1/compass/{eng}/return.txt")).text
    assert "WARNING: this file has no findings" in txt.splitlines()[4]


async def test_unreviewed_only_return_points_to_the_validation_queue(api_client, async_session,
                                                                     tmp_path, monkeypatch):
    from sqlalchemy import update
    from app.models import TaskAIScore
    from app.services import deliverable_service
    from tests.test_compass_handoff import _engagement_with_org, _seed_tasks
    monkeypatch.setattr(deliverable_service, "OUTPUT_DIR", tmp_path)
    eng, ds = await _engagement_with_org(api_client)
    await _seed_tasks(async_session, ds)
    await async_session.execute(update(TaskAIScore).values(
        review_state="unreviewed", source="model-inferred", reviewed_at=None))
    w = (await _gen(api_client, eng, "COMPASS_RETURN_JSON", ds))["warnings"][0]
    assert "6 task(s)" in w and "Validation Queue" in w


async def test_return_with_findings_and_other_deliverables_carry_no_warning(api_client, async_session,
                                                                           tmp_path, monkeypatch):
    from app.services import deliverable_service
    from tests.test_compass_handoff import _engagement_with_org, _seed_tasks
    monkeypatch.setattr(deliverable_service, "OUTPUT_DIR", tmp_path)
    eng, ds = await _engagement_with_org(api_client)
    await _seed_tasks(async_session, ds)
    assert (await _gen(api_client, eng, "COMPASS_RETURN_JSON", ds))["warnings"] == []
    assert (await _gen(api_client, eng, "COMPASS_RETURN_TXT", ds))["warnings"] == []
    assert (await _gen(api_client, eng, "XLSX_METRICS", ds))["warnings"] == []
    txt = (await api_client.get(f"/api/v1/compass/{eng}/return.txt", params={"dataset_id": ds})).text
    assert "WARNING" not in txt


# ── D54: capacity estimate safeguards (minimum evidence + H2 at 0.75) ─────────
async def _seed_more(session, ds_id, spec):
    """Add reviewed tasks: spec = [(employee_key, text, has_level)]."""
    from datetime import datetime
    from sqlalchemy import select
    from app.models import Position, Task, TaskAIScore
    pos = {p.employee_key: p for p in await session.scalars(
        select(Position).where(Position.dataset_id == ds_id))}
    for emp, text, has in spec:
        t = Task(position_id=pos[emp].id, task_text=text, extraction_source="model-inferred")
        session.add(t)
        await session.flush()
        session.add(TaskAIScore(task_id=t.id, has_level=has, capability_score=0.8, desire_score_us=0.5,
                                zone="GREEN_LIGHT" if has <= 2 else "RED_LIGHT",
                                ai_opportunity_level="L2", source="model-inferred", confidence=0.8,
                                review_state="approved", reviewed_at=datetime.utcnow()))
    await session.flush()


async def test_capacity_needs_three_reviewed_tasks_and_weights_h2(api_client, async_session):
    from tests.test_compass_handoff import _engagement_with_org, _import, _seed_tasks
    eng, ds = await _engagement_with_org(api_client)
    await _seed_tasks(async_session, ds)
    await _import(api_client, eng)
    # Super-user (1 person, RL-009): had H2 + H5; add H1 + H1 -> 4 reviewed tasks.
    # Regional VP Cargo (2 people, RL-001): had H1 (+1 unreviewed, excluded); add H2 + H4 -> 3 reviewed.
    await _seed_more(async_session, ds, [
        ("M005", "Export the daily exceptions list", 1), ("M005", "Reset user passwords", 1),
        ("M002", "Draft lane volume commentary", 2), ("M003", "Negotiate capacity with carriers", 4),
    ])
    pkt = (await api_client.get(f"/api/v1/compass/{eng}/return.json", params={"dataset_id": ds})).json()
    cap = {f["ref"]: f for f in pkt["findings"] if f["kind"] == "capacity"}
    # RL-009: 1 x (1 + 1 + 0.75 + 0) / 4 = 0.6875 -> 0.7 (unweighted would have been 0.8)
    assert cap["RL-009"]["figure"] == "0.7 FTE (estimate)"
    # RL-001: 2 x (1 + 0.75 + 0) / 3 = 1.17 -> 1.2 (unweighted would have been 1.3)
    assert cap["RL-001"]["figure"] == "1.2 FTE (estimate)"
    assert all(f["grade"] == "hypothesis" for f in cap.values())
    d = cap["RL-009"]["detail"]
    assert "2 at H1" in d and "1 at H2 (counted at 0.75)" in d and "4 reviewed" in d
    assert "Assumes every task takes equal time" in cap["RL-009"]["source_note"]
    roles = {f["ref"]: f for f in pkt["findings"] if f["kind"] == "role_impact"}
    assert "Capacity not estimated" not in roles["RL-009"]["detail"]


def test_capacity_weights_are_the_opportunity_index_weights():
    """The capacity figure and the on-screen AI Opportunity Index must count H1/H2 the same way."""
    from app.services import compass_return_service as crs
    from app.services.deliverable_builders import HAS_WEIGHTS
    assert crs.CAPACITY_WEIGHTS == {"H1": HAS_WEIGHTS["H1"], "H2": HAS_WEIGHTS["H2"]} == {"H1": 1.0, "H2": 0.75}
    assert crs.MIN_REVIEWED_FOR_CAPACITY == 3
    tsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "pages" / "WorkflowMapper.tsx").read_text()
    assert "H1 1.0" in tsx and "H2 0.75" in tsx  # the index formula shown on screen
