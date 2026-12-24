from datetime import datetime, timezone

from database import SessionLocal

from models import Notification

from services.whatsapp_service import (
    send_whatsapp_template
)


TEMPLATES = {
    "portal_welcome": "boleka_portal_welcome",
    "payment_reminder": "boleka_payment_reminder",
    "payment_received": "boleka_payment_received",
    "missed_payment": "boleka_missed_payment",
    "loan_settled": "boleka_loan_settled",
}


def process_pending_notifications():

    db = SessionLocal()

    try:

        now = datetime.utcnow()

        pending = (
            db.query(Notification)
            .filter(
                Notification.status == "pending",
                Notification.scheduled_at <= now
            )
            .order_by(Notification.created_at.asc())
            .all()
        )

        for notification in pending:

            try:

                template_name = TEMPLATES.get(
                    notification.notification_type
                )

                if not template_name:
                    raise ValueError(
                        "Unknown notification type."
                    )

                response = send_whatsapp_template(
                    phone_number=notification.recipient_phone,
                    template_name=template_name
                )

                messages = response.get(
                    "messages",
                    []
                )

                if messages:
                    notification.provider_message_id = (
                        messages[0].get("id")
                    )

                notification.status = "sent"

                notification.sent_at = now

                db.commit()

            except Exception as exc:

                notification.status = "failed"

                notification.error_message = str(exc)[:500]

                db.commit()

    finally:

        db.close()


if __name__ == "__main__":
    process_pending_notifications()
