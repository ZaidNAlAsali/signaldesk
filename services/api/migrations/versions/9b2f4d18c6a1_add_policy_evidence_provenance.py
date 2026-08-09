"""add policy evidence provenance

Revision ID: 9b2f4d18c6a1
Revises: 3fd3579beb7a
Create Date: 2026-08-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9b2f4d18c6a1"  # pragma: allowlist secret
down_revision: str | Sequence[str] | None = "3fd3579beb7a"  # pragma: allowlist secret
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Preserve legacy citations without presenting them as provider-input evidence."""
    op.alter_column(
        "analyses",
        "citations_json",
        existing_type=sa.Text(),
        existing_nullable=False,
        new_column_name="legacy_citations_json",
    )
    op.add_column(
        "analyses",
        sa.Column(
            "policy_evidence_json",
            sa.Text(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Remove provenance evidence and restore the historical column name."""
    op.drop_column("analyses", "policy_evidence_json")
    op.alter_column(
        "analyses",
        "legacy_citations_json",
        existing_type=sa.Text(),
        existing_nullable=False,
        new_column_name="citations_json",
    )
