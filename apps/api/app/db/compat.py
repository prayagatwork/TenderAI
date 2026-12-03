from __future__ import annotations

from sqlalchemy import Engine, inspect, text


SQLITE_RUNTIME_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "tender_sources": [
        ("acquisition_mode", "VARCHAR(40) NOT NULL DEFAULT 'public_html'"),
        ("access_policy", "VARCHAR(80) NOT NULL DEFAULT 'public_only_fail_closed'"),
        ("document_strategy", "VARCHAR(80) NOT NULL DEFAULT 'detail_page_links'"),
        ("health_status", "VARCHAR(80) NOT NULL DEFAULT 'unknown'"),
        ("last_checked_at", "DATETIME"),
        ("last_success_at", "DATETIME"),
        ("last_records_found", "INTEGER NOT NULL DEFAULT 0"),
        ("last_error", "TEXT NOT NULL DEFAULT ''"),
        ("operator_action", "TEXT NOT NULL DEFAULT ''"),
        ("notes", "TEXT NOT NULL DEFAULT ''"),
    ],
    "company_documents": [
        ("public_id", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("stored_object_id", "INTEGER"),
        ("issuer", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("document_number_masked", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("issued_at", "DATETIME"),
        ("expires_at", "DATETIME"),
        ("content_sha256", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("validation_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
    "partner_accounts": [
        ("roles_json", "TEXT NOT NULL DEFAULT '[]'"),
    ],
    "users": [
        ("oidc_issuer", "VARCHAR(500)"),
        ("oidc_subject", "VARCHAR(255)"),
    ],
    "stored_objects": [
        ("scan_signature", "VARCHAR(256) NOT NULL DEFAULT ''"),
        ("scan_detail", "TEXT NOT NULL DEFAULT ''"),
        ("encrypted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("encryption_algorithm", "VARCHAR(80) NOT NULL DEFAULT 'none'"),
    ],
    "document_analyses": [
        ("partner_account_id", "INTEGER"),
    ],
    "analysis_snapshots": [
        ("ownership_scope", "VARCHAR(80) NOT NULL DEFAULT 'tenant'"),
        ("integrity_version", "INTEGER NOT NULL DEFAULT 1"),
    ],
    "bid_workspaces": [
        ("ownership_scope", "VARCHAR(80) NOT NULL DEFAULT 'tenant'"),
    ],
    "outcome_events": [
        ("ownership_scope", "VARCHAR(80) NOT NULL DEFAULT 'tenant'"),
    ],
    "usage_events": [
        ("ownership_scope", "VARCHAR(80) NOT NULL DEFAULT 'tenant'"),
    ],
    "enterprise_audit_events": [
        ("integrity_version", "INTEGER NOT NULL DEFAULT 1"),
        ("signing_key_id", "VARCHAR(100) NOT NULL DEFAULT ''"),
    ],
    "outbox_events": [
        ("partner_account_id", "INTEGER"),
        ("lock_token", "VARCHAR(64)"),
    ],
}


def ensure_runtime_schema(engine: Engine) -> None:
    """Bridge local SQLite databases until formal Alembic migrations are added."""
    if engine.dialect.name != "sqlite":
        return

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table_name, columns in SQLITE_RUNTIME_COLUMNS.items():
            if table_name not in existing_tables:
                continue
            existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, ddl in columns:
                if column_name in existing_columns:
                    continue
                connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {ddl}"))
        if "company_documents" in existing_tables:
            connection.execute(
                text(
                    "UPDATE company_documents "
                    "SET public_id = 'doc_migrated_' || CAST(id AS VARCHAR) "
                    "WHERE public_id IS NULL OR public_id = ''"
                )
            )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_company_documents_public_id "
                    "ON company_documents (public_id)"
                )
            )
        for table_name in ("analysis_snapshots", "bid_workspaces", "outcome_events", "usage_events"):
            if table_name in existing_tables:
                connection.execute(
                    text(
                        f"UPDATE {table_name} "
                        "SET ownership_scope = 'partner:' || CAST(partner_account_id AS VARCHAR) "
                        "WHERE partner_account_id IS NOT NULL"
                    )
                )
