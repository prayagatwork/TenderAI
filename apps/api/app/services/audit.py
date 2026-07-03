import json
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog


def audit(db: Session, action: str, entity_type: str, entity_id: str | int = "", metadata: dict[str, Any] | None = None) -> None:
    db.add(
        AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            metadata_json=json.dumps(metadata or {}, sort_keys=True),
        )
    )
