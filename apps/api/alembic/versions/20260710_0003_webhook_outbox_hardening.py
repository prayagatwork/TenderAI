"""webhook_outbox_hardening

Revision ID: 20260710_0003
Revises: 20260710_0002
Create Date: 2026-07-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260710_0003"
down_revision: Union[str, Sequence[str], None] = "20260710_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # This is intentionally an expand-only schema change. NULL partner
    # ownership is retained as the explicit tenant-global scope. Deploy the
    # schema first, then update every producer before enabling the hardened
    # delivery worker; old producers must not keep writing ambiguous NULLs.
    with op.batch_alter_table("outbox_events", schema=None) as batch_op:
        batch_op.add_column(sa.Column("partner_account_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("lock_token", sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(
            "fk_outbox_events_partner_account_id_partner_accounts",
            "partner_accounts",
            ["partner_account_id"],
            ["id"],
        )
        batch_op.create_index(
            batch_op.f("ix_outbox_events_partner_account_id"),
            ["partner_account_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_outbox_lease",
            ["status", "locked_at"],
            unique=False,
        )

    # Prefer an explicitly targeted endpoint, then infer ownership from known
    # aggregate records. Correlated subqueries keep this portable across
    # SQLite and PostgreSQL. Unresolved rows safely remain tenant-global; we do
    # not infer ownership merely because a tenant has one partner account.
    op.execute(
        sa.text(
            """
            UPDATE outbox_events
            SET partner_account_id = (
                SELECT partner_accounts.id
                FROM webhook_endpoints
                JOIN partner_accounts
                  ON partner_accounts.id = webhook_endpoints.partner_account_id
                WHERE webhook_endpoints.id = outbox_events.endpoint_id
                  AND webhook_endpoints.tenant_id = outbox_events.tenant_id
                  AND partner_accounts.tenant_id = outbox_events.tenant_id
            )
            WHERE outbox_events.partner_account_id IS NULL
              AND outbox_events.endpoint_id IS NOT NULL
              AND EXISTS (
                  SELECT 1
                  FROM webhook_endpoints
                  JOIN partner_accounts
                    ON partner_accounts.id = webhook_endpoints.partner_account_id
                  WHERE webhook_endpoints.id = outbox_events.endpoint_id
                    AND webhook_endpoints.tenant_id = outbox_events.tenant_id
                    AND partner_accounts.tenant_id = outbox_events.tenant_id
              )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE outbox_events
            SET partner_account_id = (
                SELECT partner_accounts.id
                FROM analysis_snapshots
                JOIN partner_accounts
                  ON partner_accounts.id = analysis_snapshots.partner_account_id
                WHERE analysis_snapshots.public_id = outbox_events.aggregate_id
                  AND analysis_snapshots.tenant_id = outbox_events.tenant_id
                  AND partner_accounts.tenant_id = outbox_events.tenant_id
            )
            WHERE outbox_events.partner_account_id IS NULL
              AND outbox_events.aggregate_type = 'analysis_snapshot'
              AND EXISTS (
                  SELECT 1
                  FROM analysis_snapshots
                  JOIN partner_accounts
                    ON partner_accounts.id = analysis_snapshots.partner_account_id
                  WHERE analysis_snapshots.public_id = outbox_events.aggregate_id
                    AND analysis_snapshots.tenant_id = outbox_events.tenant_id
                    AND partner_accounts.tenant_id = outbox_events.tenant_id
              )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE outbox_events
            SET partner_account_id = (
                SELECT partner_accounts.id
                FROM bid_workspaces
                JOIN partner_accounts
                  ON partner_accounts.id = bid_workspaces.partner_account_id
                WHERE bid_workspaces.public_id = outbox_events.aggregate_id
                  AND bid_workspaces.tenant_id = outbox_events.tenant_id
                  AND partner_accounts.tenant_id = outbox_events.tenant_id
            )
            WHERE outbox_events.partner_account_id IS NULL
              AND outbox_events.aggregate_type = 'bid_workspace'
              AND EXISTS (
                  SELECT 1
                  FROM bid_workspaces
                  JOIN partner_accounts
                    ON partner_accounts.id = bid_workspaces.partner_account_id
                  WHERE bid_workspaces.public_id = outbox_events.aggregate_id
                    AND bid_workspaces.tenant_id = outbox_events.tenant_id
                    AND partner_accounts.tenant_id = outbox_events.tenant_id
              )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE outbox_events
            SET partner_account_id = (
                SELECT partner_accounts.id
                FROM outcome_events
                JOIN partner_accounts
                  ON partner_accounts.id = outcome_events.partner_account_id
                WHERE outcome_events.public_id = outbox_events.aggregate_id
                  AND outcome_events.tenant_id = outbox_events.tenant_id
                  AND partner_accounts.tenant_id = outbox_events.tenant_id
            )
            WHERE outbox_events.partner_account_id IS NULL
              AND outbox_events.aggregate_type = 'outcome'
              AND EXISTS (
                  SELECT 1
                  FROM outcome_events
                  JOIN partner_accounts
                    ON partner_accounts.id = outcome_events.partner_account_id
                  WHERE outcome_events.public_id = outbox_events.aggregate_id
                    AND outcome_events.tenant_id = outbox_events.tenant_id
                    AND partner_accounts.tenant_id = outbox_events.tenant_id
              )
            """
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("outbox_events", schema=None) as batch_op:
        batch_op.drop_index("ix_outbox_lease")
        batch_op.drop_index(batch_op.f("ix_outbox_events_partner_account_id"))
        batch_op.drop_constraint(
            "fk_outbox_events_partner_account_id_partner_accounts",
            type_="foreignkey",
        )
        batch_op.drop_column("lock_token")
        batch_op.drop_column("partner_account_id")
