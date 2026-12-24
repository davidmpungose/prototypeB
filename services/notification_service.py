from datetime import datetime

from models import Notification


def queue_notification(
    db,
    borrower,
    loan,
    notification_type,
    scheduled_at,
    idempotency_key,
):

    if not borrower.whatsapp_consent:
        return None

    if not borrower.whatsapp_enabled:
        return None

    existing = (
        db.query(Notification)
        .filter(
            Notification.idempotency_key
            == idempotency_key
        )
        .first()
    )

    if existing:
        return existing

    notification = Notification(
        borrower_id=borrower.id,
        loan_id=loan.id if loan else None,
        user_id=borrower.user_id,
        notification_type=notification_type,
        recipient_phone=borrower.phone,
        scheduled_at=scheduled_at,
        idempotency_key=idempotency_key,
        status="pending"
    )

    db.add(notification)
    db.commit()
    db.refresh(notification)

    return notification
