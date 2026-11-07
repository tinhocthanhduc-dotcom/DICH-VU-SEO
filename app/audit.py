from sqlalchemy.orm import Session

from .models import AuditLog


def log(session: Session, user_id: int | None, action: str, client_id: int | None = None, **detail) -> None:
    session.add(AuditLog(user_id=user_id, client_id=client_id, action=action, detail=detail))
