from sqlalchemy import Column, Float, Date
from sqlalchemy import Column, Integer, String, Float, Date, ForeignKey
from sqlalchemy.orm import relationship
from database import Base
from sqlalchemy.orm import Session
from datetime import date, timedelta
from services.loan_engine import calculate_interest, is_overdue


class Borrower(Base):
    __tablename__ = "borrowers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False)

    loans = relationship("Loan", back_populates="borrower")


class Loan(Base):
    __tablename__ = "loans"

    id = Column(Integer, primary_key=True)
    borrower_id = Column(Integer, ForeignKey("borrowers.id"))

    amount = Column(Float)
    date = Column(Date)

    # NEW: status field
    status = Column(String, default="Active")

    # Interest fields
    interest_rate = Column(Float, default=0.20)
    interest_accrued = Column(Float, default=0.0)
    interest_paid = Column(Float, default=0.0)
    last_interest_calc_date = Column(Date)

    borrower = relationship("Borrower", back_populates="loans")
    payments = relationship("Payment", back_populates="loan")


class Payment(Base):
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True)
    loan_id = Column(Integer, ForeignKey("loans.id"))
    amount = Column(Float)
    date = Column(Date)

    principal_portion = Column(Float, default=0.0)
    interest_portion = Column(Float, default=0.0)

    loan = relationship("Loan", back_populates="payments")


def loan_balance(db: Session, loan_id: int):
    loan = db.query(Loan).filter(Loan.id == loan_id).first()

    # SAFETY CHECK
    if loan is None:
        return 0  # or return None, but 0 keeps UI stable

    payments = db.query(Payment).filter(Payment.loan_id == loan_id).all()

    principal_paid = sum(p.principal_portion for p in payments)
    principal_balance = loan.amount - principal_paid

    interest_outstanding = loan.interest_accrued - loan.interest_paid

    return principal_balance + interest_outstanding


def is_overdue(loan, balance):
    due_date = loan.date + timedelta(days=30)
    return date.today() > due_date and balance > 0


class TransactionLog(Base):
    __tablename__ = "transaction_logs"

    id = Column(Integer, primary_key=True)
    type = Column(String)  # "loan", "payment"
    amount = Column(Float)
    date = Column(Date)
    loan_id = Column(Integer, ForeignKey("loans.id"))
