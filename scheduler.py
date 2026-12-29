import logging

from datetime import date

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from database import SessionLocal
from models import Loan

from services.loan_engine import (
    calculate_loan_state,
    is_overdue,
)

from services.notification_worker import (
    process_pending_notifications,
)


logger = logging.getLogger(__name__)


# =========================================
# SCHEDULER CONFIGURATION
# =========================================

scheduler = BackgroundScheduler(
    timezone="UTC"
)


# =========================================
# CHECK OVERDUE LOANS
# =========================================

def check_overdue_loans():

    db: Session = SessionLocal()

    try:

        loans = db.query(Loan).all()

        for loan in loans:

            state = calculate_loan_state(loan)

            balance = state["total_outstanding"]

            if is_overdue(loan, balance):

                loan.status = "Overdue"

            elif balance <= 0:

                loan.status = "Paid"

            else:

                loan.status = "Active"

        db.commit()

        logger.info(
            "Boleka overdue loan check completed."
        )

    except Exception:

        db.rollback()

        logger.exception(
            "Boleka overdue loan check failed."
        )

    finally:

        db.close()


# =========================================
# REGISTER SCHEDULED JOBS
# =========================================

scheduler.add_job(
    process_pending_notifications,
    trigger="interval",
    minutes=1,
    id="process_whatsapp_notifications",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
)


scheduler.add_job(
    check_overdue_loans,
    trigger="interval",
    days=1,
    id="check_overdue_loans",
    replace_existing=True,
    max_instances=1,
    coalesce=True,
)


# =========================================
# START SCHEDULER
# =========================================

def start_scheduler():

    if not scheduler.running:

        scheduler.start()

        logger.info(
            "Boleka notification scheduler started."
        )


# =========================================
# STOP SCHEDULER
# =========================================

def stop_scheduler():

    if scheduler.running:

        scheduler.shutdown(wait=False)

        logger.info(
            "Boleka notification scheduler stopped."
        )
