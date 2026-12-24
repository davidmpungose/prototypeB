from datetime import datetime, timezone

from models import Notification


def queue_notification(
    db,
    borrower,
    loan,
    notification_type,
    scheduled_at=None,
    idempotency_key=None,
):

    # Do not send without consent
    if not borrower.whatsapp_consent:
        return None

    # Respect lender notification preferences
    if not borrower.whatsapp_enabled:
        return None

    if scheduled_at is None:
        scheduled_at = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

    if idempotency_key is None:
        raise ValueError(
            "Notification idempotency key is required."
        )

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

    # Flush rather than commit.
    # Caller controls the transaction.
    db.flush()

    return notification
