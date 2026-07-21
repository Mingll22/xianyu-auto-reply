"""make owner and platform unb the canonical account identity"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260722_01"
down_revision = "20260721_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    indexes = {
        index["name"]
        for index in sa.inspect(op.get_bind()).get_indexes("xy_accounts")
    }
    if "uk_account_owner_unb" not in indexes:
        op.create_index(
            "uk_account_owner_unb",
            "xy_accounts",
            ["owner_id", "unb"],
            unique=True,
        )


def downgrade() -> None:
    indexes = {
        index["name"]
        for index in sa.inspect(op.get_bind()).get_indexes("xy_accounts")
    }
    if "uk_account_owner_unb" in indexes:
        op.drop_index("uk_account_owner_unb", table_name="xy_accounts")
