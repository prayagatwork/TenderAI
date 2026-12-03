"""identity_ownership_integrity

Revision ID: 20260710_0004
Revises: 20260710_0003
Create Date: 2026-07-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260710_0004"
down_revision: Union[str, Sequence[str], None] = "20260710_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _restore_sqlite_immutable_triggers() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return
    for trigger_name in (
        "trg_analysis_snapshots_no_update",
        "trg_analysis_snapshots_no_delete",
        "trg_enterprise_audit_no_update",
        "trg_enterprise_audit_no_delete",
    ):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger_name}"))
    op.execute(
        "CREATE TRIGGER trg_analysis_snapshots_no_update "
        "BEFORE UPDATE ON analysis_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'analysis snapshots are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER trg_analysis_snapshots_no_delete "
        "BEFORE DELETE ON analysis_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'analysis snapshots are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER trg_enterprise_audit_no_update "
        "BEFORE UPDATE ON enterprise_audit_events "
        "BEGIN SELECT RAISE(ABORT, 'enterprise audit events are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER trg_enterprise_audit_no_delete "
        "BEFORE DELETE ON enterprise_audit_events "
        "BEGIN SELECT RAISE(ABORT, 'enterprise audit events are immutable'); END"
    )


def _assert_unique_partner_key_prefixes() -> None:
    duplicate = op.get_bind().execute(
        sa.text(
            "SELECT key_prefix FROM partner_accounts "
            "GROUP BY key_prefix HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Duplicate partner API-key prefixes must be rotated before applying 20260710_0004."
        )


def upgrade() -> None:
    _assert_unique_partner_key_prefixes()

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("oidc_issuer", sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column("oidc_subject", sa.String(length=255), nullable=True))
        batch_op.create_unique_constraint(
            "uq_user_tenant_oidc_subject",
            ["tenant_id", "oidc_issuer", "oidc_subject"],
        )

    with op.batch_alter_table("partner_accounts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_partner_accounts_key_prefix"))
        batch_op.create_index(
            batch_op.f("ix_partner_accounts_key_prefix"),
            ["key_prefix"],
            unique=True,
        )

    with op.batch_alter_table("document_analyses", schema=None) as batch_op:
        batch_op.add_column(sa.Column("partner_account_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_document_analyses_partner_account_id_partner_accounts",
            "partner_accounts",
            ["partner_account_id"],
            ["id"],
        )
        batch_op.create_index(
            batch_op.f("ix_document_analyses_partner_account_id"),
            ["partner_account_id"],
            unique=False,
        )

    with op.batch_alter_table("analysis_snapshots", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("ownership_scope", sa.String(length=80), server_default="tenant", nullable=False)
        )
        batch_op.add_column(
            sa.Column("integrity_version", sa.Integer(), server_default="1", nullable=False)
        )
    op.execute(
        sa.text(
            "UPDATE analysis_snapshots "
            "SET ownership_scope = 'partner:' || CAST(partner_account_id AS VARCHAR) "
            "WHERE partner_account_id IS NOT NULL"
        )
    )
    with op.batch_alter_table("analysis_snapshots", schema=None) as batch_op:
        batch_op.drop_constraint("uq_snapshot_tenant_request", type_="unique")
        batch_op.create_unique_constraint(
            "uq_snapshot_owner_request",
            ["tenant_id", "ownership_scope", "request_id"],
        )
        batch_op.alter_column("ownership_scope", server_default=None)
        batch_op.alter_column("integrity_version", server_default=None)

    with op.batch_alter_table("bid_workspaces", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("ownership_scope", sa.String(length=80), server_default="tenant", nullable=False)
        )
    op.execute(
        sa.text(
            "UPDATE bid_workspaces "
            "SET ownership_scope = 'partner:' || CAST(partner_account_id AS VARCHAR) "
            "WHERE partner_account_id IS NOT NULL"
        )
    )
    with op.batch_alter_table("bid_workspaces", schema=None) as batch_op:
        batch_op.drop_constraint("uq_workspace_tenant_external", type_="unique")
        batch_op.create_unique_constraint(
            "uq_workspace_owner_external",
            ["tenant_id", "ownership_scope", "external_reference"],
        )
        batch_op.alter_column("ownership_scope", server_default=None)

    with op.batch_alter_table("usage_events", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("ownership_scope", sa.String(length=80), server_default="tenant", nullable=False)
        )
    op.execute(
        sa.text(
            "UPDATE usage_events "
            "SET ownership_scope = 'partner:' || CAST(partner_account_id AS VARCHAR) "
            "WHERE partner_account_id IS NOT NULL"
        )
    )
    with op.batch_alter_table("usage_events", schema=None) as batch_op:
        batch_op.alter_column("ownership_scope", server_default=None)
        batch_op.create_index(
            "uq_usage_readiness_reservation",
            ["tenant_id", "ownership_scope", "request_id"],
            unique=True,
            sqlite_where=sa.text("meter = 'readiness_analysis'"),
            postgresql_where=sa.text("meter = 'readiness_analysis'"),
        )

    with op.batch_alter_table("outcome_events", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("ownership_scope", sa.String(length=80), server_default="tenant", nullable=False)
        )
    op.execute(
        sa.text(
            "UPDATE outcome_events "
            "SET ownership_scope = 'partner:' || CAST(partner_account_id AS VARCHAR) "
            "WHERE partner_account_id IS NOT NULL"
        )
    )
    with op.batch_alter_table("outcome_events", schema=None) as batch_op:
        batch_op.drop_constraint("uq_outcome_tenant_external_event", type_="unique")
        batch_op.create_unique_constraint(
            "uq_outcome_owner_external_event",
            ["tenant_id", "ownership_scope", "external_event_id"],
        )
        batch_op.alter_column("ownership_scope", server_default=None)

    with op.batch_alter_table("enterprise_audit_events", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("integrity_version", sa.Integer(), server_default="1", nullable=False)
        )
        batch_op.add_column(
            sa.Column("signing_key_id", sa.String(length=100), server_default="", nullable=False)
        )
        batch_op.alter_column("integrity_version", server_default=None)
        batch_op.alter_column("signing_key_id", server_default=None)

    # 0003 could not infer document-analysis ownership because the ownership
    # column is introduced above. Backfill only through a same-tenant account.
    op.execute(
        sa.text(
            """
            UPDATE outbox_events
            SET partner_account_id = (
                SELECT partner_accounts.id
                FROM document_analyses
                JOIN partner_accounts
                  ON partner_accounts.id = document_analyses.partner_account_id
                WHERE document_analyses.public_id = outbox_events.aggregate_id
                  AND document_analyses.tenant_id = outbox_events.tenant_id
                  AND partner_accounts.tenant_id = outbox_events.tenant_id
            )
            WHERE outbox_events.partner_account_id IS NULL
              AND outbox_events.aggregate_type = 'document_analysis'
              AND EXISTS (
                  SELECT 1
                  FROM document_analyses
                  JOIN partner_accounts
                    ON partner_accounts.id = document_analyses.partner_account_id
                  WHERE document_analyses.public_id = outbox_events.aggregate_id
                    AND document_analyses.tenant_id = outbox_events.tenant_id
                    AND partner_accounts.tenant_id = outbox_events.tenant_id
              )
            """
        )
    )
    _restore_sqlite_immutable_triggers()


def downgrade() -> None:
    with op.batch_alter_table("enterprise_audit_events", schema=None) as batch_op:
        batch_op.drop_column("signing_key_id")
        batch_op.drop_column("integrity_version")

    with op.batch_alter_table("outcome_events", schema=None) as batch_op:
        batch_op.drop_constraint("uq_outcome_owner_external_event", type_="unique")
        batch_op.drop_column("ownership_scope")
        batch_op.create_unique_constraint(
            "uq_outcome_tenant_external_event",
            ["tenant_id", "external_event_id"],
        )

    with op.batch_alter_table("usage_events", schema=None) as batch_op:
        batch_op.drop_index("uq_usage_readiness_reservation")
        batch_op.drop_column("ownership_scope")

    with op.batch_alter_table("bid_workspaces", schema=None) as batch_op:
        batch_op.drop_constraint("uq_workspace_owner_external", type_="unique")
        batch_op.drop_column("ownership_scope")
        batch_op.create_unique_constraint(
            "uq_workspace_tenant_external",
            ["tenant_id", "external_reference"],
        )

    with op.batch_alter_table("analysis_snapshots", schema=None) as batch_op:
        batch_op.drop_constraint("uq_snapshot_owner_request", type_="unique")
        batch_op.drop_column("integrity_version")
        batch_op.drop_column("ownership_scope")
        batch_op.create_unique_constraint(
            "uq_snapshot_tenant_request",
            ["tenant_id", "request_id"],
        )

    with op.batch_alter_table("document_analyses", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_document_analyses_partner_account_id"))
        batch_op.drop_constraint(
            "fk_document_analyses_partner_account_id_partner_accounts",
            type_="foreignkey",
        )
        batch_op.drop_column("partner_account_id")

    with op.batch_alter_table("partner_accounts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_partner_accounts_key_prefix"))
        batch_op.create_index(
            batch_op.f("ix_partner_accounts_key_prefix"),
            ["key_prefix"],
            unique=False,
        )

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint("uq_user_tenant_oidc_subject", type_="unique")
        batch_op.drop_column("oidc_subject")
        batch_op.drop_column("oidc_issuer")
    _restore_sqlite_immutable_triggers()
