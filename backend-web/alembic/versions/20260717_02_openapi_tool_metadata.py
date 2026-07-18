"""store controlled OpenAPI tool schemas and field mappings"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260717_02"
down_revision = "20260717_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("xy_agent_tool_definitions", sa.Column("input_schema_json", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("xy_agent_tool_definitions", sa.Column("output_schema_json", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("xy_agent_tool_definitions", sa.Column("field_mapping_json", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("xy_agent_tool_definitions", sa.Column("imported_from", sa.String(length=32), nullable=True))
    op.alter_column("xy_agent_tool_definitions", "input_schema_json", server_default=None)
    op.alter_column("xy_agent_tool_definitions", "output_schema_json", server_default=None)
    op.alter_column("xy_agent_tool_definitions", "field_mapping_json", server_default=None)


def downgrade() -> None:
    op.drop_column("xy_agent_tool_definitions", "imported_from")
    op.drop_column("xy_agent_tool_definitions", "field_mapping_json")
    op.drop_column("xy_agent_tool_definitions", "output_schema_json")
    op.drop_column("xy_agent_tool_definitions", "input_schema_json")
