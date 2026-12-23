from datetime import date
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP


CENT = Decimal("0.01")


def money(value):
    return Decimal(str(value or 0)).quantize(
        CENT,
        rounding=ROUND_HALF_UP
    )


def monthly_anniversary(start_date, months):
    """
    Calculate a monthly anniversary.

    Example:
    January 31 -> February 28
    January 31 -> March 31
    """

    month_index = (
        start_date.year * 12
        + start_date.month - 1
        + months
    )

    year = month_index // 12
    month = month_index % 12 + 1

    day = min(
        start_date.day,
        monthrange(year, month)[1]
    )

    return date(year, month, day)


def calculate_loan_state(loan, as_of=None):
    """
    Calculate the complete loan position.

    Rules:
    1. First month's interest applies immediately.
    2. Payments settle current interest first.
    3. Capitalized interest is settled second.
    4. Original principal is settled third.
    5. Unpaid current interest is capitalized
       on each monthly anniversary.
    6. New monthly interest is charged after
       anniversary capitalization.
    """

    if as_of is None:
        as_of = date.today()

    if loan.date is None:
        raise ValueError("Loan commencement date is missing.")

    if as_of < loan.date:
        raise ValueError(
            "Calculation date cannot precede loan commencement."
        )

    original_principal = money(loan.amount)

    monthly_rate = Decimal(str(loan.interest_rate or 0))

    if original_principal <= 0:
        raise ValueError("Loan principal must be positive.")

    if monthly_rate < 0:
        raise ValueError("Monthly interest rate cannot be negative.")

    principal = original_principal

    capitalized_interest = money(0)

    current_interest = money(0)

    total_interest_charged = money(0)
    total_interest_paid = money(0)
    total_principal_paid = money(0)

    events = []
    payment_allocations = {}

    # First month's interest applies immediately.
    first_interest = money(
        principal * monthly_rate
    )

    current_interest += first_interest
    total_interest_charged += first_interest

    events.append({
        "date": loan.date,
        "type": "interest",
        "description": "Initial monthly interest",
        "amount": first_interest
    })

    # Retrieve payments in chronological order.
    payments = sorted(
        [
            payment
            for payment in loan.payments
            if payment.date <= as_of
        ],
        key=lambda payment: (
            payment.date,
            payment.id or 0
        )
    )

    payment_index = 0

    def process_payment(payment):
        nonlocal principal
        nonlocal capitalized_interest
        nonlocal current_interest
        nonlocal total_interest_paid
        nonlocal total_principal_paid

        amount = money(payment.amount)

        if amount <= 0:
            raise ValueError("Payment amount must be positive.")

        if payment.date < loan.date:
            raise ValueError(
                "Payment cannot precede loan commencement."
            )

        outstanding = (
            principal
            + capitalized_interest
            + current_interest
        )

        if amount > outstanding:
            raise ValueError(
                "Payment exceeds the outstanding balance."
            )

        # Current interest first
        current_interest_payment = min(
            amount,
            current_interest
        )

        current_interest -= current_interest_payment

        remaining = amount - current_interest_payment

        # Capitalized interest second
        capitalized_interest_payment = min(
            remaining,
            capitalized_interest
        )

        capitalized_interest -= capitalized_interest_payment

        remaining -= capitalized_interest_payment

        # Original principal third
        principal_payment = min(
            remaining,
            principal
        )

        principal -= principal_payment

        total_interest_paid += (
            current_interest_payment
            + capitalized_interest_payment
        )

        total_principal_paid += principal_payment

        allocation = {
            "payment_id": payment.id,
            "date": payment.date,
            "amount": amount,
            "current_interest_paid": current_interest_payment,
            "capitalized_interest_paid": capitalized_interest_payment,
            "interest_portion": (
                current_interest_payment
                + capitalized_interest_payment
            ),
            "principal_portion": principal_payment,
            "remaining_balance": (
                principal
                + capitalized_interest
                + current_interest
            )
        }

        payment_allocations[payment.id] = allocation

        events.append({
            "date": payment.date,
            "type": "payment",
            "description": "Loan repayment",
            **allocation
        })

    anniversary_number = 1

    while True:

        anniversary = monthly_anniversary(
            loan.date,
            anniversary_number
        )

        if anniversary > as_of:
            break

        # Process payments before the anniversary.
        while (
            payment_index < len(payments)
            and payments[payment_index].date < anniversary
        ):

            process_payment(payments[payment_index])
            payment_index += 1

        # Capitalize unpaid interest.
        if current_interest > 0:

            capitalized_interest += current_interest

            events.append({
                "date": anniversary,
                "type": "capitalization",
                "description": "Unpaid interest capitalized",
                "amount": current_interest
            })

            current_interest = money(0)

        # Calculate interest on the combined
        # original principal and capitalized interest.
        interest_base = principal + capitalized_interest

        if interest_base > 0:

            new_interest = money(
                interest_base * monthly_rate
            )

            current_interest += new_interest

            total_interest_charged += new_interest

            events.append({
                "date": anniversary,
                "type": "interest",
                "description": "Monthly interest charged",
                "amount": new_interest
            })

        # Payments dated on the anniversary are
        # processed after the anniversary charges.
        while (
            payment_index < len(payments)
            and payments[payment_index].date == anniversary
        ):

            process_payment(payments[payment_index])
            payment_index += 1

        anniversary_number += 1

    # Process remaining payments up to calculation date.
    while payment_index < len(payments):

        process_payment(payments[payment_index])
        payment_index += 1

    total_outstanding = (
        principal
        + capitalized_interest
        + current_interest
    )

    return {
        "original_principal": original_principal,
        "principal_outstanding": principal,
        "capitalized_interest_outstanding": capitalized_interest,
        "current_interest_outstanding": current_interest,
        "total_interest_outstanding": (
            capitalized_interest + current_interest
        ),
        "total_interest_charged": total_interest_charged,
        "total_interest_paid": total_interest_paid,
        "total_principal_paid": total_principal_paid,
        "total_outstanding": total_outstanding,
        "payment_allocations": payment_allocations,
        "events": events,
        "next_anniversary": monthly_anniversary(
            loan.date,
            anniversary_number
        )
    }


def principal_balance(loan):
    state = calculate_loan_state(loan)

    return (
        state["principal_outstanding"]
        + state["capitalized_interest_outstanding"]
    )


def interest_outstanding(loan):
    state = calculate_loan_state(loan)

    return state["current_interest_outstanding"]


def total_balance(loan):
    state = calculate_loan_state(loan)

    return state["total_outstanding"]


def apply_monthly_interest(db, loan):
    """
    Compatibility function.

    Interest is now calculated dynamically.
    This function does not modify the database.
    """

    return calculate_loan_state(loan)


def is_overdue(loan, balance):
    """
    Temporary compatibility rule.

    Proper overdue classification will eventually
    use contractual repayment due dates.
    """

    if balance <= 0:
        return False

    from datetime import timedelta

    due_date = loan.date + timedelta(days=30)

    return date.today() > due_date


def update_loan_status(db, loan):

    state = calculate_loan_state(loan)

    if state["total_outstanding"] <= CENT:
        loan.status = "Paid"

    elif is_overdue(
        loan,
        state["total_outstanding"]
    ):
        loan.status = "Overdue"

    else:
        loan.status = "Active"

    db.commit()
