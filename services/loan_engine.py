from database import SessionLocal


from datetime import date, timedelta


def calculate_interest(db, loan):
    today = date.today()

    # First time calculating interest
    if loan.last_interest_calc_date is None:
        loan.last_interest_calc_date = loan.date
        db.commit()
        return loan.interest_accrued

    days = (today - loan.last_interest_calc_date).days
    if days <= 0:
        return loan.interest_accrued

    # Remaining principal
    payments = db.query(Payment).filter(Payment.loan_id == loan.id).all()
    principal_paid = sum(p.principal_portion for p in payments)
    principal_balance = loan.amount - principal_paid

    # Daily simple interest
    daily_rate = loan.interest_rate / 365
    interest = principal_balance * daily_rate * days

    loan.interest_accrued += interest
    loan.last_interest_calc_date = today

    db.commit()
    return loan.interest_accrued


def is_overdue(loan, balance):
    """Returns True if a loan is overdue and still has a balance."""
    if balance <= 0:
        return False

    due_date = loan.date + timedelta(days=30)
    return date.today() > due_date
