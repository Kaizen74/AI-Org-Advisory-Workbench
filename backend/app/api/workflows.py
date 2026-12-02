"""Workflow Mapper router — /api/v1/workflows (Phase 5, Build Spec B2)."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import get_session
from ..services import audit_service, deliverable_service, pms_import_service
from ..services import workflow_service as svc
from ..services.claude_service import claude_service

_PPTX_MEDIA = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


class ProcessCreate(BaseModel):
    engagement_id: str
    name: str
    value_stream: Optional[str] = None


class StepCreate(BaseModel):
    name: str
    pms_step_id: Optional[str] = None  # Process Map Studio step code, e.g. S-04 (D50)


class StepUpdate(BaseModel):
    pms_step_id: Optional[str] = None


class MoveTaskBody(BaseModel):
    task_id: str
    to_step_id: str


class UnmapTaskBody(BaseModel):
    task_id: str


@router.post("", status_code=201)
async def create_process(body: ProcessCreate, session: AsyncSession = Depends(get_session)):
    proc = await svc.create_process(session, engagement_id=body.engagement_id, name=body.name,
                                    value_stream=body.value_stream)
    return {"id": proc.id, "name": proc.name, "value_stream": proc.value_stream}


@router.get("")
async def list_processes(engagement_id: str, session: AsyncSession = Depends(get_session)):
    rows = await svc.list_processes(session, engagement_id)
    return [{"id": p.id, "name": p.name, "value_stream": p.value_stream,
             "pms_stage": p.pms_stage, "pms_stage_order": p.pms_stage_order} for p in rows]


@router.post("/import-steps")
async def import_steps(engagement_id: str, apply: bool = False, file: UploadFile = File(...),
                       session: AsyncSession = Depends(get_session)):
    """Import Process Map Studio's step file (workbench-steps.csv) — D51. `apply=false` (default) is
    a preview that writes nothing; `apply=true` makes exactly the previewed changes."""
    content = await file.read()
    try:
        report = await pms_import_service.plan_import(session, engagement_id, content, apply=apply)
    except LookupError:
        raise HTTPException(status_code=404, detail="Engagement not found")
    except pms_import_service.StepFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if apply:
        await audit_service.record(session, engagement_id, "pms_steps_imported",
                                   {"rows": report["rows_read"], "totals": report["totals"],
                                    "file_keys": report["file_keys"]})
    return report


@router.post("/{process_id}/steps", status_code=201)
async def add_step(process_id: str, body: StepCreate, session: AsyncSession = Depends(get_session)):
    try:
        step = await svc.add_step(session, process_id, body.name, body.pms_step_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if step is None:
        raise HTTPException(status_code=404, detail="Process not found")
    return {"id": step.id, "seq": step.seq, "name": step.name, "linked_tasks": 0,
            "pms_step_id": step.pms_step_id}


@router.get("/{process_id}/steps")
async def list_steps(process_id: str, session: AsyncSession = Depends(get_session)):
    steps = await svc.list_steps(session, process_id)
    if steps is None:
        raise HTTPException(status_code=404, detail="Process not found")
    return {"steps": steps}


@router.post("/steps/{step_id}/map-tasks")
async def map_tasks(step_id: str, task_ids: List[str] = Body(..., embed=True),
                    session: AsyncSession = Depends(get_session)):
    result = await svc.map_tasks(session, step_id, task_ids)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/{process_id}/opportunity-matrix")
async def opportunity_matrix(process_id: str, session: AsyncSession = Depends(get_session)):
    if not claude_service.has_api_key:
        raise HTTPException(status_code=400, detail="Anthropic API key not configured")
    result = await svc.opportunity_matrix(session, process_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Process not found")
    return result


@router.get("/{process_id}/board")
async def board(process_id: str, dataset_id: str, session: AsyncSession = Depends(get_session)):
    """Full board for the Workflow Mapper: steps + their mapped tasks + the dataset's
    still-unmapped tasks (no Anthropic key required — reads persisted data only)."""
    result = await svc.board(session, process_id, dataset_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Process not found")
    return result


@router.post("/{process_id}/move-task")
async def move_task(process_id: str, body: MoveTaskBody,
                    session: AsyncSession = Depends(get_session)):
    """Move a task to a different step within this process (drag-to-remap)."""
    result = await svc.move_task(session, process_id, body.task_id, body.to_step_id)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/{process_id}/unmap-task")
async def unmap_task(process_id: str, body: UnmapTaskBody,
                     session: AsyncSession = Depends(get_session)):
    """Remove a task from this process (returns it to the unmapped tray)."""
    return await svc.unmap_task(session, process_id, body.task_id)


@router.post("/{process_id}/reset-board")
async def reset_board(process_id: str, session: AsyncSession = Depends(get_session)):
    """Clear the board: unmap every task from this process."""
    result = await svc.reset_board(session, process_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Process not found")
    return result


@router.patch("/steps/{step_id}")
async def update_step(step_id: str, body: StepUpdate, session: AsyncSession = Depends(get_session)):
    """Set or clear the Process Map Studio step ID (S-nn) so the two apps can be joined on it."""
    try:
        result = await svc.set_step_pms_id(session, step_id, body.pms_step_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Step not found")
    return result


@router.delete("/steps/{step_id}")
async def delete_step(step_id: str, session: AsyncSession = Depends(get_session)):
    """Delete a step (its linked tasks return to the unmapped tray)."""
    if not await svc.delete_step(session, step_id):
        raise HTTPException(status_code=404, detail="Step not found")
    return {"deleted": step_id}


@router.delete("/{process_id}")
async def delete_process(process_id: str, session: AsyncSession = Depends(get_session)):
    """Delete a process and all of its steps + task links."""
    if not await svc.delete_process(session, process_id):
        raise HTTPException(status_code=404, detail="Process not found")
    return {"deleted": process_id}


# ── Export the finalized workflow (no API key — reads persisted data) ─────────
@router.get("/export.csv")
async def export_csv(engagement_id: str, dataset_id: str,
                     session: AsyncSession = Depends(get_session)):
    """CSV of every task mapped to a step/process across the engagement (finalized workflow)."""
    data = await svc.export_workflow_csv(session, engagement_id, dataset_id)
    return Response(
        content=data, media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=workflow_map.csv"},
    )


@router.get("/export.pptx")
async def export_pptx(engagement_id: str, dataset_id: str,
                      session: AsyncSession = Depends(get_session)):
    """PowerPoint deck visualizing the finalized workflow (same builder as PPTX_WORKFLOW)."""
    data = await deliverable_service.build_workflow_deck(session, engagement_id, dataset_id)
    return Response(
        content=data, media_type=_PPTX_MEDIA,
        headers={"Content-Disposition": "attachment; filename=workflow_map.pptx"},
    )


# ── Export the Landscape & Roll-up views (D48) — deck/CSV mirrors of what's on screen ─────────
def _band_list(bands: Optional[str]) -> Optional[List[str]]:
    """Parse the `bands=H1,H2` filter (the Landscape's Agency toggles). Blank/absent = no filter,
    so a default export is the unfiltered plot."""
    if not bands:
        return None
    picked = [b.strip().upper() for b in bands.split(",") if b.strip()]
    return picked or None


@router.get("/landscape.csv")
async def landscape_csv(dataset_id: str, reviewed_only: bool = False, bands: Optional[str] = None,
                        session: AsyncSession = Depends(get_session)):
    """CSV of the AI-opportunity landscape: one row per plotted (capability-scored) task."""
    data = await svc.export_landscape_csv(session, dataset_id, reviewed_only=reviewed_only,
                                          bands=_band_list(bands))
    return Response(
        content=data, media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=ai_landscape.csv"},
    )


@router.get("/landscape.pptx")
async def landscape_pptx(dataset_id: str, reviewed_only: bool = False, bands: Optional[str] = None,
                         session: AsyncSession = Depends(get_session)):
    """PowerPoint mirror of the Landscape view (capability × desire, WORKBank quadrants)."""
    data = await deliverable_service.build_landscape_deck(session, dataset_id,
                                                          reviewed_only=reviewed_only,
                                                          bands=_band_list(bands))
    return Response(
        content=data, media_type=_PPTX_MEDIA,
        headers={"Content-Disposition": "attachment; filename=ai_landscape.pptx"},
    )


@router.get("/rollup.csv")
async def rollup_csv(dataset_id: str, session: AsyncSession = Depends(get_session)):
    """CSV of the org-hierarchy roll-up: one row per role, depth-first in on-screen order."""
    data = await svc.export_rollup_csv(session, dataset_id)
    return Response(
        content=data, media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=org_rollup.csv"},
    )


@router.get("/rollup.pptx")
async def rollup_pptx(dataset_id: str, session: AsyncSession = Depends(get_session)):
    """PowerPoint mirror of the Roll-up view (reporting lines, own/team, index, H-mix bars)."""
    data = await deliverable_service.build_rollup_deck(session, dataset_id)
    return Response(
        content=data, media_type=_PPTX_MEDIA,
        headers={"Content-Disposition": "attachment; filename=org_rollup.pptx"},
    )
