from datetime import datetime, timezone

from database import SessionLocal

from models import (
    Notification,
    Borrower,
    Loan,
)

from services.whatsapp_service import (
    send_whatsapp_template
)


TEMPLATES = {
    "portal_welcome": "boleka_portal_welcome",
    "payment_received": "boleka_payment_received",
}


def text_parameter(value):

    return {
        "type": "text",
        "text": str(value)
    }


def build_template_components(
    notification,
    borrower,
    loan,
):

    portal_url = (
        f"https://uvicorn-prototypemain-production.up.railway.app"
        f"/customer/{borrower.portal_token}"
    )

    if notification.notification_type == "portal_welcome":

        return [
            {
                "type": "body",
                "parameters": [
                    text_parameter(borrower.name),
                    text_parameter(portal_url),
                ]
            }
        ]

    if notification.notification_type == "payment_received":

        return [
            {
                "type": "body",
                "parameters": [
                    text_parameter(borrower.name),
                    text_parameter(loan.id),
                    text_parameter(portal_url),
                ]
            }
        ]

    raise ValueError(
        "Unsupported notification type."
    )


def process_pending_notifications():

    db = SessionLocal()

    try:

        now = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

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

                borrower = (
                    db.query(Borrower)
                    .filter(
                        Borrower.id == notification.borrower_id,
                        Borrower.user_id == notification.user_id
                    )
                    .first()
                )

                if not borrower:
                    raise ValueError(
                        "Borrower not found."
                    )

                if not borrower.whatsapp_consent:
                    notification.status = "cancelled"
                    db.commit()
                    continue

                if not borrower.whatsapp_enabled:
                    notification.status = "cancelled"
                    db.commit()
                    continue

                loan = (
                    db.query(Loan)
                    .filter(
                        Loan.id == notification.loan_id,
                        Loan.borrower_id == borrower.id,
                        Loan.user_id == notification.user_id
                    )
                    .first()
                )

                if not loan:
                    raise ValueError(
                        "Loan not found."
                    )

                template_name = TEMPLATES.get(
                    notification.notification_type
                )

                if not template_name:
                    raise ValueError(
                        "Unsupported notification type."
                    )

                components = build_template_components(
                    notification,
                    borrower,
                    loan
                )

                response = send_whatsapp_template(
                    phone_number=notification.recipient_phone,
                    template_name=template_name,
                    components=components
                )

                messages = response.get("messages", [])

                if messages:
                    notification.provider_message_id = (
                        messages[0].get("id")
                    )

                notification.status = "sent"
                notification.sent_at = now
                notification.error_message = None

                db.commit()

            except Exception as exc:

                db.rollback()

                notification.status = "failed"
                notification.error_message = str(exc)[:500]

                db.commit()

    finally:

        db.close()


if __name__ == "__main__":
    process_pending_notifications()
