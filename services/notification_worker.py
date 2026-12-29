import logging

from datetime import datetime, timezone

from database import SessionLocal

from models import (
    Notification,
    Borrower,
    Loan,
)

from services.whatsapp_service import (
    send_whatsapp_template,
)


logger = logging.getLogger(__name__)


# =========================================
# WHATSAPP TEMPLATES
# =========================================

TEMPLATES = {
    "portal_welcome": "jaspers_market_plain_text_v1 ",
    "payment_received": "jaspers_market_order_confirmation_v1",
}


# =========================================
# TEMPLATE PARAMETERS
# =========================================

def text_parameter(value):

    return {
        "type": "text",
        "text": str(value),
    }


# =========================================
# BUILD MESSAGE COMPONENTS
# =========================================

def build_template_components(
    notification,
    borrower,
    loan,
):

    portal_url = (
        "https://uvicorn-prototypemain-production.up.railway.app"
        f"/customer/{borrower.portal_token}"
    )

    if notification.notification_type == "portal_welcome":

        return [
            {
                "type": "body",
                "parameters": [
                    text_parameter(borrower.name),
                    text_parameter(portal_url),
                ],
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
                ],
            }
        ]

    raise ValueError(
        "Unsupported notification type."
    )


# =========================================
# PROCESS PENDING NOTIFICATIONS
# =========================================

def process_pending_notifications():

    logger.info(
        "Boleka WhatsApp notification worker started."
    )

    db = SessionLocal()

    processed = 0
    sent = 0
    failed = 0
    cancelled = 0

    try:

        now = datetime.now(
            timezone.utc
        ).replace(tzinfo=None)

        pending = (
            db.query(Notification)
            .filter(
                Notification.status == "pending",
                Notification.scheduled_at <= now,
            )
            .order_by(
                Notification.created_at.asc()
            )
            .all()
        )

        logger.info(
            "Boleka WhatsApp: %s pending notifications ready.",
            len(pending),
        )

        for notification in pending:

            processed += 1

            try:

                # -----------------------------
                # FIND BORROWER
                # -----------------------------

                borrower = (
                    db.query(Borrower)
                    .filter(
                        Borrower.id == notification.borrower_id,
                        Borrower.user_id == notification.user_id,
                    )
                    .first()
                )

                if not borrower:

                    raise ValueError(
                        "Borrower not found."
                    )

                # -----------------------------
                # CHECK WHATSAPP CONSENT
                # -----------------------------

                if not borrower.whatsapp_consent:

                    notification.status = "cancelled"

                    db.commit()

                    cancelled += 1

                    continue

                if not borrower.whatsapp_enabled:

                    notification.status = "cancelled"

                    db.commit()

                    cancelled += 1

                    continue

                # -----------------------------
                # FIND LOAN
                # -----------------------------

                loan = (
                    db.query(Loan)
                    .filter(
                        Loan.id == notification.loan_id,
                        Loan.borrower_id == borrower.id,
                        Loan.user_id == notification.user_id,
                    )
                    .first()
                )

                if not loan:

                    raise ValueError(
                        "Loan not found."
                    )

                # -----------------------------
                # SELECT WHATSAPP TEMPLATE
                # -----------------------------

                template_name = TEMPLATES.get(
                    notification.notification_type
                )

                if not template_name:

                    raise ValueError(
                        "Unsupported notification type."
                    )

                # -----------------------------
                # BUILD TEMPLATE COMPONENTS
                # -----------------------------

                components = build_template_components(
                    notification,
                    borrower,
                    loan,
                )

                # -----------------------------
                # SEND WHATSAPP MESSAGE
                # -----------------------------

                response = send_whatsapp_template(
                    phone_number=notification.recipient_phone,
                    template_name=template_name,
                    components=components,
                )

                messages = response.get(
                    "messages",
                    []
                )

                if not messages:

                    raise RuntimeError(
                        "WhatsApp API returned no message ID."
                    )

                message_id = messages[0].get(
                    "id"
                )

                if not message_id:

                    raise RuntimeError(
                        "WhatsApp API response missing message ID."
                    )

                # -----------------------------
                # MARK MESSAGE AS SENT
                # -----------------------------

                notification.provider_message_id = message_id

                notification.status = "sent"

                notification.sent_at = now

                notification.error_message = None

                db.commit()

                sent += 1

                logger.info(
                    "WhatsApp notification %s accepted by Meta.",
                    notification.id,
                )

            except Exception as exc:

                db.rollback()

                try:

                    notification.status = "failed"

                    notification.error_message = str(exc)[:500]

                    db.commit()

                    failed += 1

                except Exception:

                    db.rollback()

                    logger.exception(
                        "Could not save failure status for notification %s.",
                        notification.id,
                    )

                logger.exception(
                    "WhatsApp notification %s failed.",
                    notification.id,
                )

    except Exception:

        logger.exception(
            "Boleka WhatsApp worker failed."
        )

        raise

    finally:

        db.close()

    logger.info(
        "Boleka WhatsApp worker finished: "
        "processed=%s sent=%s failed=%s cancelled=%s",
        processed,
        sent,
        failed,
        cancelled,
    )


# =========================================
# MANUAL EXECUTION
# =========================================

if __name__ == "__main__":

    process_pending_notifications()
