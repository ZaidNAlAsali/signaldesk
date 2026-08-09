"""enforce audit events append only

Revision ID: c7a1e5d4f2b9
Revises: 9b2f4d18c6a1
Create Date: 2026-08-09

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c7a1e5d4f2b9"  # pragma: allowlist secret
down_revision: str | Sequence[str] | None = "9b2f4d18c6a1"  # pragma: allowlist secret
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Repair the PostgreSQL append-only control without changing table shape."""
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_event_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_trigger
                WHERE tgrelid = 'audit_events'::regclass
                  AND tgname = 'audit_events_append_only'
                  AND NOT tgisinternal
            ) THEN
                CREATE TRIGGER audit_events_append_only
                BEFORE UPDATE OR DELETE ON audit_events
                FOR EACH ROW EXECUTE FUNCTION prevent_audit_event_mutation();
            END IF;
        END;
        $$
        """
    )


def downgrade() -> None:
    """Keep the baseline-owned safety control until the baseline removes its table."""
    # The published initial revision created this function and trigger and its
    # downgrade removes them. Leaving them in place here both preserves that
    # revision's invariant and allows a complete downgrade to base to succeed.
