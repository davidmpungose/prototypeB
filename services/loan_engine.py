from datetime import date, timedelta


def principal_balance(loan):
    return max(
        0,
        loan.amount
        - sum(p.principal_portion for p in loan.payments)
    )


def interest_outstanding(loan):
    return max(
        0,
        loan.interest_accrued - loan.interest_paid
    )


def total_balance(loan):
    return (
        principal_balance(loan)
        + interest_outstanding(loan)
    )


def apply_monthly_interest(db, loan):

    today = date.today()

    if loan.last_interest_calc_date is None:
        loan.last_interest_calc_date = loan.date
        db.commit()
        return

    months_elapsed = (
        (today.year - loan.last_interest_calc_date.year) * 12
        + (today.month - loan.last_interest_calc_date.month)
    )

    monthly_rate = loan.interest_rate

    if months_elapsed <= 0:
        return

    for _ in range(months_elapsed):

        current_principal = principal_balance(loan)

        if current_principal <= 0:
            break

        monthly_interest = (
            current_principal
            * monthly_rate
        )

        loan.interest_accrued += monthly_interest

    loan.last_interest_calc_date = date(
        today.year,
        today.month,
        1
    )

    db.commit()


def update_loan_status(db, loan):

    balance = total_balance(loan)

    if balance <= 0.01:
        loan.status = "Paid"

    elif is_overdue(loan, balance):
        loan.status = "Overdue"

    else:
        loan.status = "Active"

    db.commit()


def is_overdue(loan, balance):

    if balance <= 0:
        return False

    due_date = loan.date + timedelta(days=30)

    return date.today() > due_date
