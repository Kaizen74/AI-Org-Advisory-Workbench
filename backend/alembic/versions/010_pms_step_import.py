"""Process Map Studio step-file import: stage on processes, reference fields on steps

Revision ID: 010_pms_step_import
Revises: 009_compass_handoff
Create Date: 2026-12-02

D51 — additive and reversible: new nullable columns on processes and process_steps only.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "010_pms_step_import"
down_revision: Union[str, None] = "009_compass_handoff"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = [
    ("processes", "pms_stage", sa.String(length=255)),
    ("processes", "pms_stage_order", sa.Integer()),
    ("process_steps", "pms_kind", sa.String(length=32)),
    ("process_steps", "pms_lane_role", sa.String(length=255)),
    ("process_steps", "pms_compass_role", sa.String(length=32)),
    ("process_steps", "pms_phase", sa.String(length=255)),
    ("process_steps", "pms_work_type", sa.String(length=32)),
    ("process_steps", "pms_rule_or_judgment", sa.String(length=16)),
    ("process_steps", "pms_work_min", sa.Float()),
    ("process_steps", "pms_wait_min", sa.Float()),
    ("process_steps", "pms_system_of_record", sa.String(length=255)),
    ("process_steps", "pms_in_latest_map", sa.Boolean()),
]


def upgrade() -> None:
    for table, name, type_ in _COLUMNS:
        op.add_column(table, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for table in ("process_steps", "processes"):
        names = [n for t, n, _ in _COLUMNS if t == table]
        with op.batch_alter_table(table) as batch:
            for name in reversed(names):
                batch.drop_column(name)
