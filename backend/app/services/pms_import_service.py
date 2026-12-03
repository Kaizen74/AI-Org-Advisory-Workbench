"""Import Process Map Studio's step file — `workbench-steps.csv` (D51).

Process Map Studio maps a value stream one STAGE at a time, on a common list of steps whose codes
(`S-nn`) are the same in every unit. Its step file has one row per step on a published map. This
service turns that file into Workbench processes and steps:

  * one process per stage, named `<Pilot> <Stage>`, with `value_stream` = the Pilot (`VS-nn`);
  * its steps in file order, each with `pms_step_id` = the Step code (`S-nn`);
  * the step's lane role, kind, phase, work type, rule-or-judgment, minutes and system of record
    are kept as REFERENCE ONLY — they never change task scoring.

Importing again (steps matched by `S-nn` within the stage's process): names and reference fields are
updated, new codes are added at their position, steps no longer in the file stay in place marked
"not in the latest map" (`pms_in_latest_map = False`). Task links are never touched, so tasks already
mapped to a step stay mapped. A row whose code is not `S-nn` is reported and skipped. A file from a
different engagement key is flagged, never blocked.

The file may have 13 columns (today) or 15 (with Stage and Stage order). Without them, the stage is
the Phase column and the stage order is the order in which each phase first appears.

`plan_import(..., apply=False)` writes nothing and returns what WOULD change (the preview). The same
function with `apply=True` makes exactly those changes, so the preview and the result cannot drift.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Engagement, Process, ProcessStep, TaskLink

STEP_CODE_RE = re.compile(r"^S-\d{1,6}$")
PILOT_RE = re.compile(r"^VS-\d+$")

# Column name in the file -> internal key. Matched by header name (case/space-insensitive), so a file
# with the two new columns, or with columns in another order, reads the same.
COLUMNS = {
    "engagement key": "key",
    "pilot": "pilot",
    "step code": "code",
    "step": "name",
    "kind": "kind",
    "lane role": "lane_role",
    "compass role": "compass_role",
    "phase": "phase",
    "work type": "work_type",
    "rule or judgment": "rule_or_judgment",
    "rule or judgement": "rule_or_judgment",
    "work min": "work_min",
    "wait min": "wait_min",
    "system of record": "system_of_record",
    "stage": "stage",
    "stage order": "stage_order",
}
REQUIRED = ("pilot", "code", "name")
WORK_TYPES = {"clear": "Clear", "complicated": "Complicated", "complex": "Complex", "chaotic": "Chaotic"}
KINDS = {"activity": "Activity", "decision": "Decision", "approval": "Approval"}

# Step fields that come from the file (model attribute -> parsed key). Compared on re-import.
_STEP_FIELDS = {
    "name": "name",
    "pms_kind": "kind",
    "pms_lane_role": "lane_role",
    "pms_compass_role": "compass_role",
    "pms_phase": "phase",
    "pms_work_type": "work_type",
    "pms_rule_or_judgment": "rule_or_judgment",
    "pms_work_min": "work_min",
    "pms_wait_min": "wait_min",
    "pms_system_of_record": "system_of_record",
}


class StepFileError(Exception):
    """The file cannot be read at all. The message is plain language for the consultant."""


# ── Reading the file ─────────────────────────────────────────────────────────
def _decode(content: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):  # BOM-tolerant; cp1252 if re-saved by Excel on Windows
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise StepFileError("This file could not be read as text. Export it again from Process Map "
                        "Studio (Exports → \"AI Org Advisory Workbench step file\").")


def _norm_header(h: str) -> str:
    return " ".join((h or "").replace("﻿", "").strip().lower().split())


def _num(value: str) -> Tuple[Optional[float], bool]:
    """(number or None, ok). Blank is ok; anything else non-numeric is not."""
    v = (value or "").strip()
    if not v:
        return None, True
    try:
        return float(v.replace(",", "")), True
    except ValueError:
        return None, False


def parse_step_file(content: bytes) -> Dict:
    """Parse the step file into clean rows + plain-language problems. Raises StepFileError when the
    file as a whole is unusable (not CSV, required columns missing)."""
    text = _decode(content)
    if not text.strip():
        raise StepFileError("The file is empty.")
    first = text.splitlines()[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        raise StepFileError("The file is empty.")
    index: Dict[str, int] = {}
    for i, h in enumerate(header):
        key = COLUMNS.get(_norm_header(h))
        if key and key not in index:
            index[key] = i
    missing = [c for c in REQUIRED if c not in index]
    if missing:
        names = {"pilot": "Pilot", "code": "Step code", "name": "Step"}
        raise StepFileError(
            "This does not look like Process Map Studio's step file: the column(s) "
            + ", ".join(f"\"{names[m]}\"" for m in missing)
            + " are missing. Export it from Process Map Studio (Exports → \"AI Org Advisory "
              "Workbench step file\") and try again.")

    has_stage_cols = "stage" in index
    rows: List[Dict] = []
    skipped: List[str] = []
    notes: List[str] = []
    for line_no, raw in enumerate(reader, start=2):
        if not any((c or "").strip() for c in raw):
            continue  # blank line

        def get(key: str) -> str:
            i = index.get(key)
            return (raw[i] if i is not None and i < len(raw) else "").strip()

        code = get("code").upper()
        name = get("name")
        pilot = get("pilot").upper()
        if not STEP_CODE_RE.match(code):
            skipped.append(f"Row {line_no}: step code \"{get('code') or '(blank)'}\" is not in the "
                           "form S-04, so the row was skipped.")
            continue
        if not name:
            skipped.append(f"Row {line_no} ({code}): the step has no name, so the row was skipped.")
            continue
        if not pilot:
            skipped.append(f"Row {line_no} ({code}): the Pilot column is blank, so the row was skipped.")
            continue
        if not PILOT_RE.match(pilot):
            notes.append(f"Row {line_no} ({code}): Pilot \"{pilot}\" is not in the usual form VS-01; "
                         "it was used as given.")
        work_min, ok1 = _num(get("work_min"))
        wait_min, ok2 = _num(get("wait_min"))
        if not (ok1 and ok2):
            notes.append(f"Row {line_no} ({code}): a minutes value is not a number and was left blank.")
        rj = get("rule_or_judgment").lower()
        rj = {"judgement": "judgment"}.get(rj, rj)
        if rj not in ("", "rule", "judgment"):
            notes.append(f"Row {line_no} ({code}): \"Rule or judgment\" is \"{rj}\"; kept as given.")
        wt = get("work_type")
        kind = get("kind")
        phase = get("phase")
        stage = get("stage") if has_stage_cols else ""
        stage = stage or phase  # no Stage column (or blank cell) -> the phase is the stage
        order_raw = get("stage_order")
        stage_order: Optional[int] = None
        if order_raw:
            n, ok = _num(order_raw)
            stage_order = int(n) if ok and n is not None else None
        rows.append({
            "line": line_no, "key": get("key"), "pilot": pilot, "code": code, "name": name,
            "kind": KINDS.get(kind.lower(), kind) or None,
            "lane_role": get("lane_role") or None,
            "compass_role": get("compass_role").upper() or None,
            "phase": phase or None,
            "work_type": WORK_TYPES.get(wt.lower(), wt) or None,
            "rule_or_judgment": rj or None,
            "work_min": work_min, "wait_min": wait_min,
            "system_of_record": get("system_of_record") or None,
            "stage": stage, "stage_order": stage_order,
        })
    if not rows and not skipped:
        raise StepFileError("The file has a header row but no steps.")
    return {"rows": rows, "skipped": skipped, "notes": notes, "has_stage_columns": has_stage_cols}


def process_name(pilot: str, stage: str) -> str:
    return f"{pilot} {stage}".strip()


def _group_by_stage(rows: List[Dict]) -> Tuple[List[Dict], List[str]]:
    """Group rows into (pilot, stage) groups in stage order; steps keep file order. A code repeated
    within one stage keeps its first row (the repeat is reported)."""
    groups: Dict[Tuple[str, str], Dict] = {}
    first_seen: List[Tuple[str, str]] = []
    problems: List[str] = []
    for r in rows:
        k = (r["pilot"], r["stage"])
        if k not in groups:
            groups[k] = {"pilot": r["pilot"], "stage": r["stage"], "rows": [], "codes": set(),
                         "stage_order": None}
            first_seen.append(k)
        g = groups[k]
        if r["code"] in g["codes"]:
            problems.append(f"Row {r['line']}: step {r['code']} appears twice in stage "
                            f"\"{r['stage'] or '(no stage)'}\"; the second row was skipped.")
            continue
        g["codes"].add(r["code"])
        g["rows"].append(r)
        if g["stage_order"] is None and r["stage_order"] is not None:
            g["stage_order"] = r["stage_order"]
    # Stage order: the file's Stage order when given, else order of first appearance (per pilot).
    appearance: Dict[str, int] = {}
    ordered = []
    for k in first_seen:
        g = groups[k]
        appearance[g["pilot"]] = appearance.get(g["pilot"], 0) + 1
        if g["stage_order"] is None:
            g["stage_order"] = appearance[g["pilot"]]
        ordered.append(g)
    pilots_order = list(dict.fromkeys(g["pilot"] for g in ordered))
    ordered.sort(key=lambda g: (pilots_order.index(g["pilot"]), g["stage_order"]))
    return ordered, problems


def _merge_order(existing: List[ProcessStep], file_codes: List[str],
                 by_code: Dict[str, ProcessStep]) -> List[object]:
    """Final step order for one process. Steps in the file follow file order; a step that is NOT in
    the file (hand-typed, or dropped from the map) stays right after the step it followed before.
    Returns a list whose items are existing ProcessStep objects or codes (str) for new steps."""
    in_file = set(file_codes)
    result: List[object] = [by_code.get(c, c) for c in file_codes]
    anchor: Optional[object] = None  # the last in-file step seen while walking the current order
    pending_front: List[ProcessStep] = []
    after: Dict[int, List[ProcessStep]] = {}
    for s in existing:
        if s.pms_step_id and s.pms_step_id in in_file:
            anchor = s
            continue
        if anchor is None:
            pending_front.append(s)
        else:
            after.setdefault(id(anchor), []).append(s)
    final: List[object] = list(pending_front)
    for item in result:
        final.append(item)
        final.extend(after.get(id(item), []))
    return final


async def plan_import(session: AsyncSession, engagement_id: str, content: bytes,
                      apply: bool = False) -> Dict:
    """Preview (apply=False, writes nothing) or apply the import. Raises StepFileError for an
    unreadable file. Returns a plain-language report."""
    eng = await session.get(Engagement, engagement_id)
    if eng is None:
        raise LookupError("engagement")
    parsed = parse_step_file(content)
    groups, dup_problems = _group_by_stage(parsed["rows"])
    skipped = parsed["skipped"] + dup_problems
    notes = list(parsed["notes"])
    if not parsed["has_stage_columns"]:
        notes.append("This file has no Stage column, so each Phase was used as a stage, in the "
                     "order the phases first appear.")

    # Engagement key: flagged, never blocked.
    flags: List[str] = []
    file_keys = sorted({r["key"] for r in parsed["rows"] if r["key"]})
    if len(file_keys) > 1:
        flags.append("The file mixes engagement keys (" + ", ".join(file_keys) + ").")
    if file_keys and eng.compass_key and eng.compass_key not in file_keys:
        flags.append(f"This file is from engagement {', '.join(file_keys)}, but this engagement's "
                     f"key is {eng.compass_key}. Check you chose the right engagement.")
    elif file_keys and not eng.compass_key:
        flags.append(f"This file is from engagement {', '.join(file_keys)}; this engagement is not "
                     "linked to a Capability Compass key, so the key could not be checked.")

    procs = list(await session.scalars(select(Process).where(Process.engagement_id == engagement_id)
                                       .order_by(Process.created_at)))
    by_name = {p.name.strip().lower(): p for p in procs}

    report_procs: List[Dict] = []
    totals = {"processes_created": 0, "steps_added": 0, "steps_renamed": 0, "steps_updated": 0,
              "steps_reordered": 0, "steps_not_in_latest_map": 0, "steps_back_in_map": 0}
    seen_steps: set = set()  # ids of steps present in this file
    file_pilots = {g["pilot"] for g in groups}

    for g in groups:
        name = process_name(g["pilot"], g["stage"])
        proc = by_name.get(name.lower())
        created = proc is None
        changes: List[str] = []
        if created:
            totals["processes_created"] += 1
            changes.append(f"Create process \"{name}\" (value stream {g['pilot']}) with "
                           f"{len(g['rows'])} step(s).")
            existing: List[ProcessStep] = []
            if apply:
                proc = Process(engagement_id=engagement_id, name=name, value_stream=g["pilot"],
                               pms_stage=g["stage"] or None, pms_stage_order=g["stage_order"])
                session.add(proc)
                await session.flush()
                by_name[name.lower()] = proc
        else:
            existing = list(await session.scalars(
                select(ProcessStep).where(ProcessStep.process_id == proc.id).order_by(ProcessStep.seq)))
            if apply:
                if proc.value_stream != g["pilot"]:
                    proc.value_stream = g["pilot"]
                if proc.pms_stage != (g["stage"] or None):
                    proc.pms_stage = g["stage"] or None
                if proc.pms_stage_order != g["stage_order"]:
                    proc.pms_stage_order = g["stage_order"]

        by_code = {s.pms_step_id: s for s in existing if s.pms_step_id}
        file_codes = [r["code"] for r in g["rows"]]
        rows_by_code = {r["code"]: r for r in g["rows"]}
        final = _merge_order(existing, file_codes, by_code)
        reordered_here = 0

        for pos, item in enumerate(final, start=1):
            if isinstance(item, str):  # a new code
                r = rows_by_code[item]
                totals["steps_added"] += 1
                if not created:
                    changes.append(f"Add step {item} \"{r['name']}\" at position {pos}.")
                if apply:
                    step = ProcessStep(process_id=proc.id, seq=pos, name=r["name"], pms_step_id=item,
                                       pms_in_latest_map=True)
                    for attr, key in _STEP_FIELDS.items():
                        setattr(step, attr, r[key])
                    session.add(step)
                    await session.flush()
                    seen_steps.add(step.id)
                continue
            step = item
            if step.pms_step_id in rows_by_code:
                seen_steps.add(step.id)
                r = rows_by_code[step.pms_step_id]
                if step.name != r["name"]:
                    totals["steps_renamed"] += 1
                    changes.append(f"Rename step {step.pms_step_id} from \"{step.name}\" to "
                                   f"\"{r['name']}\" (its mapped tasks stay).")
                other = [a for a in _STEP_FIELDS if a != "name" and getattr(step, a) != r[_STEP_FIELDS[a]]]
                if other:
                    totals["steps_updated"] += 1
                    changes.append(f"Update the reference details of step {step.pms_step_id}.")
                if step.pms_in_latest_map is False:
                    totals["steps_back_in_map"] += 1
                    changes.append(f"Step {step.pms_step_id} is back in the latest map.")
                if apply:
                    for attr, key in _STEP_FIELDS.items():
                        if getattr(step, attr) != r[key]:
                            setattr(step, attr, r[key])
                    if step.pms_in_latest_map is not True:
                        step.pms_in_latest_map = True
            if step.seq != pos:
                reordered_here += 1
                if apply:
                    step.seq = pos
        if reordered_here:
            totals["steps_reordered"] += reordered_here
            changes.append(f"Re-number {reordered_here} step(s) so the order matches the map.")
        report_procs.append({"name": name, "value_stream": g["pilot"], "stage": g["stage"],
                             "stage_order": g["stage_order"], "action": "create" if created else "update",
                             "steps": len(g["rows"]), "changes": changes})

    # Steps imported earlier, for a pilot in this file, that are no longer in it -> "not in the latest
    # map". Covers a step dropped from a stage AND a whole stage renamed/removed. Hand-typed steps
    # (never imported: pms_in_latest_map is None) are never touched.
    stale: List[str] = []
    for proc in await session.scalars(select(Process).where(Process.engagement_id == engagement_id)):
        if proc.value_stream not in file_pilots:
            continue
        for step in await session.scalars(select(ProcessStep).where(ProcessStep.process_id == proc.id)):
            if step.id in seen_steps or step.pms_in_latest_map is not True:
                continue
            linked = await session.scalar(select(TaskLink.id).where(
                TaskLink.process_step_id == step.id).limit(1))
            stale.append(f"Step {step.pms_step_id} \"{step.name}\" in \"{proc.name}\" is not in this "
                         "file: it stays in place, marked \"not in the latest map\""
                         + (" (its mapped tasks stay)." if linked else "."))
            totals["steps_not_in_latest_map"] += 1
            if apply:
                step.pms_in_latest_map = False

    if apply:
        await session.flush()
    changed = any(totals.values())
    return {
        "applied": apply,
        "engagement_id": engagement_id,
        "file_keys": file_keys,
        "engagement_key": eng.compass_key,
        "has_stage_columns": parsed["has_stage_columns"],
        "rows_read": len(parsed["rows"]),
        "processes": report_procs,
        "stale": stale,
        "totals": totals,
        "changed": changed,
        "skipped": skipped,
        "flags": flags,
        "notes": notes,
    }


# ── W2: judgment steps placed in an automation zone ──────────────────────────
AUTOMATION_BANDS = ("H1", "H2")  # the app's automation band (D47/D50)
JUDGMENT_WORK_TYPES = ("Complex", "Chaotic")
JUDGMENT_FLAG = ("This step is a judgment step in Process Map Studio: consider augmentation, not "
                 "automation.")


def judgment_reason(step: Optional[ProcessStep]) -> Optional[str]:
    """Why Process Map Studio treats a step as judgment work, or None."""
    if step is None:
        return None
    reasons = []
    if (step.pms_rule_or_judgment or "").lower() == "judgment":
        reasons.append("marked Judgment")
    if step.pms_work_type in JUDGMENT_WORK_TYPES:
        reasons.append(f"work type {step.pms_work_type}")
    if not reasons:
        return None
    code = f"Step {step.pms_step_id}" if step.pms_step_id else "This step"
    return f"{code} is " + " and ".join(reasons) + " in Process Map Studio"


def judgment_flag(step: Optional[ProcessStep], band: Optional[str]) -> Optional[Dict]:
    """A flag (never a block) when a task on a judgment step sits in the automation band. The
    Workbench's own scoring is unchanged."""
    if band not in AUTOMATION_BANDS:
        return None
    reason = judgment_reason(step)
    if reason is None:
        return None
    return {"message": JUDGMENT_FLAG,
            "reason": f"{reason}; this task is at {band} (automation)."}


def step_reference(step: ProcessStep) -> Optional[Dict]:
    """The step's Process Map Studio reference fields for display (None for a hand-typed step)."""
    if step.pms_in_latest_map is None:
        return None
    return {
        "kind": step.pms_kind, "lane_role": step.pms_lane_role,
        "compass_role": step.pms_compass_role, "phase": step.pms_phase,
        "work_type": step.pms_work_type, "rule_or_judgment": step.pms_rule_or_judgment,
        "work_min": step.pms_work_min, "wait_min": step.pms_wait_min,
        "system_of_record": step.pms_system_of_record,
        "in_latest_map": bool(step.pms_in_latest_map),
        "judgment_reason": judgment_reason(step),
    }
