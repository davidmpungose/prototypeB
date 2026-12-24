from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Date,
    ForeignKey,
    Boolean,
    DateTime,
    UniqueConstraint
)


from sqlalchemy.orm import relationship
from sqlalchemy.orm import Session

from datetime import date, timedelta, datetime

from database import Base


# ==================================
# USERS
# ==================================

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)

    username = Column(
        String,
        unique=True,
        nullable=False
    )

    password_hash = Column(
        String,
        nullable=False
    )

    borrowers = relationship(
        "Borrower",
        back_populates="user"
    )

    loans = relationship(
        "Loan",
        back_populates="user"
    )


# ==================================
# BORROWERS
# ==================================

class Borrower(Base):

    __tablename__ = "borrowers"

    # ==================================
    # BORROWER IDENTIFICATION
    # ==================================

    id = Column(
        Integer,
        primary_key=True,
        index=True
    )

    name = Column(
        String,
        nullable=False
    )

    phone = Column(
        String,
        nullable=False
    )

    # National ID number
    # Used to prevent duplicate registration
    id_number = Column(
        String,
        nullable=False,
        unique=True
    )

    # ==================================
    # CUSTOMER PORTAL
    # ==================================

    # Secure token for borrower portal access
    portal_token = Column(
        String,
        nullable=False,
        unique=True
    )

    # ==================================
    # WHATSAPP NOTIFICATION SETTINGS
    # ==================================

    # Whether the borrower has consented
    # to receive WhatsApp notifications
    whatsapp_consent = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false"
    )

    # Whether WhatsApp notifications are
    # currently enabled for this borrower
    whatsapp_enabled = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false"
    )

    # Date and time consent was recorded
    whatsapp_consent_at = Column(
        DateTime,
        nullable=True
    )

    # ==================================
    # LENDER OWNERSHIP
    # ==================================

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    # ==================================
    # RELATIONSHIPS
    # ==================================

    user = relationship(
        "User",
        back_populates="borrowers"
    )

    loans = relationship(
        "Loan",
        back_populates="borrower"
    )


# ==================================
# LOANS
# ==================================


class Loan(Base):
    __tablename__ = "loans"

    id = Column(
        Integer,
        primary_key=True
    )

    borrower_id = Column(
        Integer,
        ForeignKey("borrowers.id")
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id")
    )

    amount = Column(Float)

    date = Column(Date)

    status = Column(
        String,
        default="Active"
    )

# Monthly interest rate
# Example:
# 0.20 = 20% per month
    interest_rate = Column(
        Float,
        default=0.20
    )

    # Total interest generated
    interest_accrued = Column(
        Float,
        default=0.0
    )

    # Total interest repaid
    interest_paid = Column(
        Float,
        default=0.0
    )

    last_interest_calc_date = Column(
        Date,
        nullable=True
    )

    borrower = relationship(
        "Borrower",
        back_populates="loans"
    )

    user = relationship(
        "User",
        back_populates="loans"
    )

    payments = relationship(
        "Payment",
        back_populates="loan",
        cascade="all, delete-orphan"
    )


# ==================================
# PAYMENTS
# ==================================

class Payment(Base):
    __tablename__ = "payments"

    id = Column(
        Integer,
        primary_key=True
    )

    loan_id = Column(
        Integer,
        ForeignKey("loans.id")
    )

    amount = Column(Float)

    date = Column(Date)

    # Portion used to reduce principal
    principal_portion = Column(
        Float,
        default=0.0
    )

    # Portion used to settle interest
    interest_portion = Column(
        Float,
        default=0.0
    )

    loan = relationship(
        "Loan",
        back_populates="payments"
    )


# ==================================
# TRANSACTION LOGS
# ==================================

class TransactionLog(Base):
    __tablename__ = "transaction_logs"

    id = Column(
        Integer,
        primary_key=True
    )

    type = Column(String)

    amount = Column(Float)

    date = Column(Date)

    loan_id = Column(
        Integer,
        ForeignKey("loans.id")
    )


class Notification(Base):

    __tablename__ = "notifications"

    id = Column(
        Integer,
        primary_key=True
    )

    borrower_id = Column(
        Integer,
        ForeignKey("borrowers.id"),
        nullable=False
    )

    loan_id = Column(
        Integer,
        ForeignKey("loans.id"),
        nullable=True
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    notification_type = Column(
        String,
        nullable=False
    )

    recipient_phone = Column(
        String,
        nullable=False
    )

    status = Column(
        String,
        default="pending",
        nullable=False
    )

    scheduled_at = Column(
        DateTime,
        nullable=True
    )

    sent_at = Column(
        DateTime,
        nullable=True
    )

    provider_message_id = Column(
        String,
        nullable=True
    )

    error_message = Column(
        String,
        nullable=True
    )

    idempotency_key = Column(
        String,
        unique=True,
        nullable=False
    )

    created_at = Column(
        DateTime,
        default=datetime.utcnow
    )

# ==================================
# BALANCE HELPERS
# ==================================


def principal_balance(
    loan: Loan
):
    """
    Remaining principal after all
    principal repayments.
    """

    principal_paid = sum(
        payment.principal_portion
        for payment in loan.payments
    )

    return max(
        0,
        loan.amount - principal_paid
    )


def interest_outstanding(
    loan: Loan
):
    """
    Interest generated
    minus interest repaid.
    """

    return max(
        0,
        loan.interest_accrued
        - loan.interest_paid
    )


def total_balance(
    loan: Loan
):
    """
    Full loan exposure.
    """

    return (
        principal_balance(loan)
        + interest_outstanding(loan)
    )


def loan_balance(
    db: Session,
    loan_id: int
):

    loan = (
        db.query(Loan)
        .filter(Loan.id == loan_id)
        .first()
    )

    if not loan:
        return 0

    return total_balance(loan)


def is_overdue(
    loan,
    balance
):

    if balance <= 0:
        return False

    due_date = loan.date + timedelta(days=30)

    return date.today() > due_date
