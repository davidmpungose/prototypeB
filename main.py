import auth
from scheduler import (
    start_scheduler,
    stop_scheduler,
)

from services.notification_service import queue_notification
from models import *
import uuid
from datetime import datetime, date, timedelta, timezone

import phonenumbers

from services.loan_engine import (
    calculate_loan_state,
    apply_monthly_interest,
    principal_balance,
    interest_outstanding,
    total_balance,
    update_loan_status,
    is_overdue,
)

from decimal import Decimal, InvalidOperation


from fastapi import FastAPI, Request, Form, Depends, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from fastapi.responses import StreamingResponse

from services.statement_pdf import generate_loan_statement


from database import engine, get_db

print(
    "BOLEKA DATABASE:",
    engine.dialect.name
)


app = FastAPI()


@app.on_event("startup")
async def startup_scheduler():

    start_scheduler()


@app.on_event("shutdown")
async def shutdown_scheduler():

    stop_scheduler()

# Sessions for login
app.add_middleware(SessionMiddleware, secret_key="supersecretkey")

app.mount("/static", StaticFiles(directory="static"), name="static")


def inject_current_user(request: Request):

    user_id = request.session.get("user_id")

    if not user_id:
        return {"user": None}

    db_generator = get_db()

    db = next(db_generator)

    try:

        user = (
            db.query(User)
            .filter(User.id == user_id)
            .first()
        )

        if not user:
            return {"user": None}

        return {
            "user": {
                "id": user.id,
                "username": user.username
            }
        }

    finally:

        db_generator.close()


templates = Jinja2Templates(
    directory="templates",
    context_processors=[inject_current_user]
)

# ----- Dashboard helpers -----


def total_borrowers(db: Session, user: User):
    return db.query(Borrower).filter(Borrower.user_id == user.id).count()


def total_loans(db: Session, user: User):
    return db.query(Loan).filter(Loan.user_id == user.id).count()


def total_money_lent(db: Session, user: User):
    return sum(l.amount for l in db.query(Loan).filter(Loan.user_id == user.id))


def total_money_received(db: Session, user: User):
    return sum(
        p.amount
        for p in db.query(Payment)
        .join(Loan)
        .filter(Loan.user_id == user.id)
    )


def calculate_available_funds(db: Session, user: User):
    loans_amount = total_money_lent(db, user)
    payments_amount = total_money_received(db, user)
    return payments_amount - loans_amount


# ----- Auth helper -----
def get_current_user(request: Request, db: Session = Depends(get_db)):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(
            status_code=303,
            detail="Redirect to login",
            headers={"Location": "/login"},
        )
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=303,
            detail="Redirect to login",
            headers={"Location": "/login"},
        )
    return user


@app.get("/register", response_class=HTMLResponse)
async def register_form(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})


@app.post("/register")
async def register(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    username = form["username"]
    password = form["password"]

    print("PASSWORD LENGTH:", len(password), repr(password))

    # Check if username exists
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        return templates.TemplateResponse(
            "register.html",
            {"request": request, "error": "Username already exists"}
        )

    hashed = auth.hash_password(password)

    # Create user
    user = User(username=username, password_hash=hashed)
    db.add(user)
    db.commit()
    db.refresh(user)

    # Redirect to login
    return RedirectResponse("/login", status_code=303)


# ----- Auth routes -----
@app.get("/login", response_class=HTMLResponse)
async def login_form(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})


@app.post("/login")
async def login(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    username = form["username"]
    password = form["password"]

    user = db.query(User).filter(User.username == username).first()

    if not user or not auth.verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Invalid username or password"},
        )

    request.session["user_id"] = user.id
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ----- Dashboard -----
@app.get("/", response_class=HTMLResponse)
@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    context = {
        "request": request,
        "borrowers_count": total_borrowers(db, user),
        "loans_count": total_loans(db, user),
        "money_lent": total_money_lent(db, user),
        "money_received": total_money_received(db, user),
        "available": calculate_available_funds(db, user),
        "overdue_count": 0,   # can be computed later
        "upcoming_count": 0,  # can be computed later
        "user": user,
    }
    return templates.TemplateResponse("dashboard.html", context)


# ----- Borrowers -----
@app.get("/borrowers", response_class=HTMLResponse)
async def borrowers_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    borrowers = db.query(Borrower).filter(Borrower.user_id == user.id).all()

    enriched = []
    for b in borrowers:
        loans = db.query(Loan).filter(Loan.borrower_id == b.id).all()
        payments = (
            db.query(Payment)
            .join(Loan)
            .filter(Loan.borrower_id == b.id)
            .all()
        )

        total_loans_amount = sum(l.amount for l in loans)
        total_paid = sum(p.amount for p in payments)
        outstanding = total_loans_amount - total_paid

        enriched.append(
            {
                "id": b.id,
                "name": b.name,
                "phone": b.phone,
                "total_loans": len(loans),
                "total_paid": total_paid,
                "outstanding": outstanding,
            }
        )

    return templates.TemplateResponse(
        "borrowers.html",
        {"request": request, "borrowers": enriched},
    )


@app.post("/borrowers/new")
async def add_borrower(
    request: Request,

    name: str = Form(...),
    phone: str = Form(...),
    id_number: str = Form(...),

    whatsapp_consent: str | None = Form(None),

    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):

    # =====================================
    # CLEAN INPUT
    # =====================================

    name = name.strip()
    phone = phone.strip()
    id_number = id_number.strip().upper()

    consent_given = whatsapp_consent == "yes"

    # =====================================
    # VALIDATE REQUIRED FIELDS
    # =====================================

    if not name or not phone or not id_number:

        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "user": user,
                "error": "All fields are required."
            },
            status_code=400
        )

    # =====================================
    # VALIDATE INTERNATIONAL PHONE NUMBER
    # =====================================

    try:

        # Require international format, e.g. +268...
        parsed_phone = phonenumbers.parse(
            phone,
            None
        )

        if not phonenumbers.is_valid_number(parsed_phone):
            raise ValueError("Invalid phone number")

        normalized_phone = phonenumbers.format_number(
            parsed_phone,
            phonenumbers.PhoneNumberFormat.E164
        )

    except (phonenumbers.NumberParseException, ValueError):

        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "user": user,
                "error": (
                    "Enter a valid international phone number "
                    "including the country code, for example "
                    "+26876123456."
                )
            },
            status_code=400
        )

    # =====================================
    # CHECK DUPLICATE NATIONAL ID
    # =====================================

    existing_borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id_number == id_number
        )
        .first()
    )

    if existing_borrower:

        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "user": user,
                "error": (
                    "A borrower with this ID number "
                    "is already registered."
                )
            },
            status_code=409
        )

    # =====================================
    # CREATE BORROWER
    # =====================================

    borrower = Borrower(

        name=name,

        phone=normalized_phone,

        id_number=id_number,

        portal_token=uuid.uuid4().hex,

        user_id=user.id,

        whatsapp_consent=consent_given,

        whatsapp_enabled=consent_given,

        whatsapp_consent_at=(
            datetime.now(timezone.utc).replace(tzinfo=None)
            if consent_given
            else None
        )

    )

    # =====================================
    # SAVE TO DATABASE
    # =====================================

    try:

        db.add(borrower)

        db.commit()

        db.refresh(borrower)

    except IntegrityError:

        db.rollback()

        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "user": user,
                "error": (
                    "This ID number is already registered "
                    "or the borrower could not be saved."
                )
            },
            status_code=409
        )

    # =====================================
    # REDIRECT TO BORROWER PORTFOLIO
    # =====================================

    return RedirectResponse(
        url="/borrowers",
        status_code=303
    )


@app.get("/borrowers/new", response_class=HTMLResponse)
async def add_borrower_form(
    request: Request,
):
    return templates.TemplateResponse(
        "add_borrower.html",
        {
            "request": request
        }
    )


# @app.post("/borrowers/new")
# async def add_borrower(
#     name: str = Form(...),
#     phone: str = Form(...),
#     db: Session = Depends(get_db),
#     user: User = Depends(get_current_user),
# ):
#     borrower = Borrower(name=name, phone=phone, user_id=user.id)
#     db.add(borrower)
#     db.commit()
#     db.refresh(borrower)
#     return RedirectResponse("/borrowers", status_code=303)

@app.get("/borrowers/{borrower_id}", response_class=HTMLResponse)
async def borrower_detail(
    request: Request,
    borrower_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):

    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id == borrower_id,
            Borrower.user_id == user.id
        )
        .first()
    )

    if not borrower:
        return HTMLResponse(
            "Borrower not found",
            status_code=404
        )

    loans = (
        db.query(Loan)
        .filter(
            Loan.borrower_id == borrower.id
        )
        .all()
    )

    for loan in loans:
        apply_monthly_interest(db, loan)

    active_loan = (
        db.query(Loan)
        .filter(
            Loan.borrower_id == borrower.id,
            Loan.status == "Active"
        )
        .first()
    )

    payments = (
        db.query(Payment)
        .join(Loan)
        .filter(
            Loan.borrower_id == borrower.id
        )
        .order_by(Payment.date.desc())
        .all()
    )

    total_loans = sum(
        loan.amount
        for loan in loans
    )

    total_paid = sum(
        payment.amount
        for payment in payments
    )

    if active_loan:

        principal_outstanding = principal_balance(active_loan)

        interest_due = interest_outstanding(active_loan)

        balance_due = total_balance(active_loan)

    else:

        principal_outstanding = 0
        interest_due = 0
        balance_due = 0

    return templates.TemplateResponse(
        "borrower_detail.html",
        {
            "request": request,
            "borrower": borrower,
            "loans": loans,
            "payments": payments,
            "total_loans": total_loans,
            "total_paid": total_paid,
            "active_loan": active_loan,
            "principal_balance": principal_outstanding,
            "interest_outstanding": interest_due,
            "total_balance": balance_due,

            "portal_link": f"/customer/{borrower.portal_token}",
        },
    )


@app.get("/customer/{portal_token}", response_class=HTMLResponse)
async def customer_portal(
    request: Request,
    portal_token: str,
    db: Session = Depends(get_db),
):

    borrower = (
        db.query(Borrower)
        .filter(Borrower.portal_token == portal_token)
        .first()
    )

    if not borrower:
        raise HTTPException(
            status_code=404,
            detail="Customer account not found"
        )

    loans = (
        db.query(Loan)
        .filter(Loan.borrower_id == borrower.id)
        .order_by(Loan.id.desc())
        .all()
    )

    payments = (
        db.query(Payment)
        .join(Loan, Payment.loan_id == Loan.id)
        .filter(Loan.borrower_id == borrower.id)
        .order_by(Payment.date.desc(), Payment.id.desc())
        .all()
    )

    loan_states = [
        calculate_loan_state(loan)
        for loan in loans
    ]

    original_principal = sum(
        state["principal_outstanding"]
        for state in loan_states
    )

    capitalized_interest = sum(
        state["capitalized_interest_outstanding"]
        for state in loan_states
    )

    current_interest = sum(
        state["current_interest_outstanding"]
        for state in loan_states
    )

    total_outstanding = sum(
        state["total_outstanding"]
        for state in loan_states
    )

    return templates.TemplateResponse(
        "customer_portal.html",
        {
            "request": request,
            "borrower": borrower,
            "loans": loans,
            "payments": payments,
            "original_principal": original_principal,
            "capitalized_interest": capitalized_interest,
            "current_interest": current_interest,
            "balance": total_outstanding,
        },
    )


@app.get("/customer/{portal_token}/summary")
async def customer_account_summary(
    portal_token: str,
    db: Session = Depends(get_db),
):

    borrower = (
        db.query(Borrower)
        .filter(Borrower.portal_token == portal_token)
        .first()
    )

    if not borrower:
        raise HTTPException(
            status_code=404,
            detail="Customer account not found"
        )

    loans = (
        db.query(Loan)
        .filter(Loan.borrower_id == borrower.id)
        .order_by(Loan.id.desc())
        .all()
    )

    payments = (
        db.query(Payment)
        .join(Loan, Payment.loan_id == Loan.id)
        .filter(Loan.borrower_id == borrower.id)
        .order_by(Payment.date.desc(), Payment.id.desc())
        .all()
    )

    loan_summaries = []

    total_original_principal = 0
    total_capitalized_interest = 0
    total_current_interest = 0
    total_outstanding = 0

    for loan in loans:

        state = calculate_loan_state(loan)

        total_original_principal += state[
            "principal_outstanding"
        ]

        total_capitalized_interest += state[
            "capitalized_interest_outstanding"
        ]

        total_current_interest += state[
            "current_interest_outstanding"
        ]

        total_outstanding += state[
            "total_outstanding"
        ]

        loan_summaries.append({
            "id": loan.id,
            "status": loan.status,
            "original_amount": float(
                state["original_principal"]
            ),
            "monthly_interest_rate": float(
                loan.interest_rate * 100
            ),
            "principal_outstanding": float(
                state["principal_outstanding"]
            ),
            "capitalized_interest": float(
                state["capitalized_interest_outstanding"]
            ),
            "current_interest": float(
                state["current_interest_outstanding"]
            ),
            "total_balance": float(
                state["total_outstanding"]
            ),
        })

    return {
        "original_principal": float(
            total_original_principal
        ),
        "capitalized_interest": float(
            total_capitalized_interest
        ),
        "current_interest": float(
            total_current_interest
        ),
        "balance": float(
            total_outstanding
        ),
        "loans": loan_summaries,
        "payments": [
            {
                "id": payment.id,
                "loan_id": payment.loan_id,
                "date": str(payment.date),
                "amount": float(payment.amount),
                "interest_portion": float(
                    payment.interest_portion or 0
                ),
                "principal_portion": float(
                    payment.principal_portion or 0
                ),
            }
            for payment in payments
        ],
    }


@app.get("/customer/{portal_token}/statement/{loan_id}")
async def customer_download_statement(
    portal_token: str,
    loan_id: int,
    db: Session = Depends(get_db),
):
    borrower = (
        db.query(Borrower)
        .filter(Borrower.portal_token == portal_token)
        .first()
    )

    if not borrower:
        raise HTTPException(status_code=404)

    loan = (
        db.query(Loan)
        .filter(
            Loan.id == loan_id,
            Loan.borrower_id == borrower.id
        )
        .first()
    )

    if not loan:
        raise HTTPException(status_code=404)

    apply_monthly_interest(db, loan)

    payments = (
        db.query(Payment)
        .filter(Payment.loan_id == loan.id)
        .order_by(Payment.date.asc())
        .all()
    )

    pdf = generate_loan_statement(
        borrower=borrower,
        loan=loan,
        payments=payments,
        principal_due=principal_balance(loan),
        interest_due=interest_outstanding(loan),
    )

    return StreamingResponse(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f'attachment; filename="boleka_statement_{loan.id}.pdf"'
        }
    )


@app.get("/loans", response_class=HTMLResponse)
async def loans_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    loans = (
        db.query(Loan)
        .filter(Loan.user_id == user.id)
        .all()
    )

    enriched = []

    for loan in loans:

        apply_monthly_interest(db, loan)

        borrower = (
            db.query(Borrower)
            .filter(
                Borrower.id == loan.borrower_id
            )
            .first()
        )

        principal_outstanding = principal_balance(loan)

        interest_due = interest_outstanding(loan)

        total_due = total_balance(loan)

        update_loan_status(db, loan)

        enriched.append(
            {
                "id": loan.id,

                "borrower_name": (
                    borrower.name
                    if borrower
                    else "Unknown"
                ),

                "amount": loan.amount,

                "date": loan.date,

                "status": loan.status,

                "interest_rate": loan.interest_rate,

                "principal_balance": principal_outstanding,

                "interest_outstanding": interest_due,

                "balance": total_due,
            }
        )

    return templates.TemplateResponse(
        "loans.html",
        {
            "request": request,
            "loans": enriched,
        },
    )


@app.get("/loans/new", response_class=HTMLResponse)
async def add_loan_form(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    borrowers = db.query(Borrower).filter(Borrower.user_id == user.id).all()
    return templates.TemplateResponse(
        "add_loan.html",
        {"request": request, "borrowers": borrowers},
    )


@app.post("/loans/new")
async def create_loan(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):

    form = await request.form()

    try:
        borrower_id = int(form["borrower_id"])
        amount = Decimal(str(form["amount"]))
        interest_percent = Decimal(
            str(form["interest_rate"])
        )

        date_obj = datetime.strptime(
            form["date"],
            "%Y-%m-%d"
        ).date()

    except (ValueError, KeyError, InvalidOperation):
        raise HTTPException(
            status_code=400,
            detail="Invalid loan information."
        )

    if (
        not amount.is_finite()
        or amount <= 0
        or not interest_percent.is_finite()
        or interest_percent < 0
        or interest_percent > 100
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid loan amount or interest rate."
        )

    if amount != amount.quantize(Decimal("0.01")):
        raise HTTPException(
            status_code=400,
            detail="Loan amount cannot exceed two decimal places."
        )

    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id == borrower_id,
            Borrower.user_id == user.id
        )
        .first()
    )

    if not borrower:
        raise HTTPException(
            status_code=404,
            detail="Borrower not found."
        )

    # Count existing loans before creating this one.
    existing_loan_count = (
        db.query(Loan)
        .filter(
            Loan.borrower_id == borrower.id
        )
        .count()
    )

    loan = Loan(
        borrower_id=borrower.id,
        amount=float(amount),
        date=date_obj,
        status="Active",
        interest_rate=float(
            interest_percent / Decimal("100")
        ),
        user_id=user.id,
    )

    try:
        db.add(loan)
        db.flush()

        # Send portal invitation only after first loan.
        if existing_loan_count == 0:

            queue_notification(
                db=db,
                borrower=borrower,
                loan=loan,
                notification_type="portal_welcome",
                idempotency_key=(
                    f"portal_welcome:{borrower.id}"
                ),
            )

        db.commit()

    except Exception:
        db.rollback()
        raise

    return RedirectResponse(
        url="/loans",
        status_code=303
    )


@app.get("/loans/{loan_id}", response_class=HTMLResponse)
async def loan_detail(
    request: Request,
    loan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):

    # Retrieve only loans belonging to the logged-in lender
    loan = (
        db.query(Loan)
        .filter(
            Loan.id == loan_id,
            Loan.user_id == user.id
        )
        .first()
    )

    if not loan:
        raise HTTPException(
            status_code=404,
            detail="Loan not found"
        )

    # Retrieve borrower
    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id == loan.borrower_id,
            Borrower.user_id == user.id
        )
        .first()
    )

    if not borrower:
        raise HTTPException(
            status_code=404,
            detail="Borrower not found"
        )

    # Retrieve payment history
    payments = (
        db.query(Payment)
        .filter(Payment.loan_id == loan.id)
        .order_by(
            Payment.date.desc(),
            Payment.id.desc()
        )
        .all()
    )

    # Calculate current financial state
    state = calculate_loan_state(loan)

    # Update loan status
    update_loan_status(db, loan)

    # Total repayments received
    money_received = sum(
        payment.amount
        for payment in payments
    )

    return templates.TemplateResponse(
        "loan_detail.html",
        {
            "request": request,
            "user": user,
            "loan": loan,
            "borrower": borrower,
            "payments": payments,

            # New calculation engine
            "loan_state": state,

            # Existing template compatibility
            "principal_balance": (
                state["principal_outstanding"]
                + state["capitalized_interest_outstanding"]
            ),
            "interest_outstanding": (
                state["current_interest_outstanding"]
            ),
            "balance": state["total_outstanding"],
            "money_received": money_received,
        },
    )
# ----- Payments -----


@app.get("/loans/{loan_id}/pay", response_class=HTMLResponse)
async def pay_loan(
    request: Request,
    loan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    loan = (
        db.query(Loan)
        .filter(
            Loan.id == loan_id,
            Loan.user_id == user.id
        )
        .first()
    )

    if not loan:
        return HTMLResponse(
            "Loan not found",
            status_code=404
        )

    # Apply any missed monthly interest
    apply_monthly_interest(db, loan)

    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id == loan.borrower_id
        )
        .first()
    )

    principal_outstanding = principal_balance(loan)

    interest_due = interest_outstanding(loan)

    total_due = total_balance(loan)

    return templates.TemplateResponse(
        "record_payment.html",
        {
            "request": request,
            "loan": loan,
            "borrower": borrower,

            "principal_balance": principal_outstanding,

            "interest_outstanding": interest_due,

            "balance": total_due,
        },
    )


@app.get("/loans/{loan_id}/statement")
async def officer_download_statement(
    loan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    loan = (
        db.query(Loan)
        .join(Borrower, Loan.borrower_id == Borrower.id)
        .filter(
            Loan.id == loan_id,
            Borrower.user_id == user.id
        )
        .first()
    )

    if not loan:
        raise HTTPException(status_code=404)

    borrower = (
        db.query(Borrower)
        .filter(Borrower.id == loan.borrower_id)
        .first()
    )

    apply_monthly_interest(db, loan)

    payments = (
        db.query(Payment)
        .filter(Payment.loan_id == loan.id)
        .order_by(Payment.date.asc())
        .all()
    )

    pdf = generate_loan_statement(
        borrower=borrower,
        loan=loan,
        payments=payments,
        principal_due=principal_balance(loan),
        interest_due=interest_outstanding(loan),
    )

    return StreamingResponse(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f'attachment; filename="boleka_statement_{loan.id}.pdf"'
        }
    )


@app.post("/record_payment")
async def record_payment(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # =====================================
    # READ PAYMENT FORM
    # =====================================

    form = await request.form()

    try:
        loan_id = int(form["loan_id"])

        payment_amount = Decimal(
            str(form["amount"])
        )

        payment_date = datetime.strptime(
            form["date"],
            "%Y-%m-%d"
        ).date()

    except (ValueError, KeyError, InvalidOperation):
        raise HTTPException(
            status_code=400,
            detail="Invalid payment information."
        )

    # =====================================
    # VALIDATE PAYMENT AMOUNT
    # =====================================

    if (
        not payment_amount.is_finite()
        or payment_amount <= 0
    ):
        raise HTTPException(
            status_code=400,
            detail="Payment amount must be positive."
        )

    if payment_amount != payment_amount.quantize(
        Decimal("0.01")
    ):
        raise HTTPException(
            status_code=400,
            detail="Payment amount cannot exceed two decimal places."
        )

    # =====================================
    # RETRIEVE AUTHORIZED LOAN
    # =====================================

    loan = (
        db.query(Loan)
        .filter(
            Loan.id == loan_id,
            Loan.user_id == user.id
        )
        .first()
    )

    if not loan:
        raise HTTPException(
            status_code=404,
            detail="Loan not found."
        )

    # =====================================
    # VALIDATE PAYMENT DATE
    # =====================================

    if payment_date < loan.date:
        raise HTTPException(
            status_code=400,
            detail="Payment date cannot precede loan date."
        )

    if payment_date > date.today():
        raise HTTPException(
            status_code=400,
            detail="Future-dated payments are not supported."
        )

    # =====================================
    # CREATE PAYMENT RECORD
    # =====================================

    payment = Payment(
        loan_id=loan.id,
        amount=float(payment_amount),
        date=payment_date,
        principal_portion=0,
        interest_portion=0
    )

    try:

        # =====================================
        # SAVE PAYMENT TEMPORARILY
        # =====================================

        db.add(payment)
        db.flush()

        # Ensure payment is available to the engine
        db.refresh(loan)

        # =====================================
        # CALCULATE LOAN STATE
        # =====================================

        state = calculate_loan_state(loan)

        # =====================================
        # RECALCULATE PAYMENT ALLOCATIONS
        # =====================================

        for existing_payment in loan.payments:

            allocation = state[
                "payment_allocations"
            ].get(existing_payment.id)

            if allocation:

                existing_payment.interest_portion = float(
                    allocation["interest_portion"]
                )

                existing_payment.principal_portion = float(
                    allocation["principal_portion"]
                )

        # =====================================
        # UPDATE INTEREST SUMMARY
        # =====================================

        loan.interest_accrued = float(
            state["total_interest_charged"]
        )

        loan.interest_paid = float(
            state["total_interest_paid"]
        )

        loan.last_interest_calc_date = date.today()

        # =====================================
        # UPDATE LOAN STATUS
        # =====================================

        if state["total_outstanding"] <= Decimal("0.01"):

            loan.status = "Paid"

        elif is_overdue(
            loan,
            state["total_outstanding"]
        ):

            loan.status = "Overdue"

        else:

            loan.status = "Active"

        # =====================================
        # CREATE TRANSACTION LOG
        # =====================================

        log = TransactionLog(
            type="payment",
            loan_id=loan.id,
            amount=float(payment_amount),
            date=payment_date
        )

        db.add(log)

        # =====================================
        # QUEUE WHATSAPP NOTIFICATION
        # =====================================

        borrower = (
            db.query(Borrower)
            .filter(
                Borrower.id == loan.borrower_id,
                Borrower.user_id == user.id
            )
            .first()
        )

        if borrower:

            queue_notification(
                db=db,
                borrower=borrower,
                loan=loan,
                notification_type="payment_received",
                idempotency_key=(
                    f"payment_received:{payment.id}"
                ),
            )

        # =====================================
        # COMMIT EVERYTHING TOGETHER
        # =====================================

        db.commit()

    # =====================================
    # HANDLE VALIDATION ERRORS
    # =====================================

    except ValueError as exc:

        db.rollback()

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    # =====================================
    # HANDLE UNEXPECTED ERRORS
    # =====================================

    except Exception:

        db.rollback()
        raise

    # =====================================
    # REDIRECT AFTER SUCCESS
    # =====================================

    return RedirectResponse(
        url=f"/loans/{loan.id}",
        status_code=303
    )


@app.get("/loans/overdue", response_class=HTMLResponse)
async def overdue_loans(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    loans = db.query(Loan).filter(Loan.user_id == user.id).all()
    overdue_list = []

    for loan in loans:
        balance = loan_balance(db, loan.id)
        if is_overdue(loan, balance):
            borrower = db.query(Borrower).filter(
                Borrower.id == loan.borrower_id).first()
            overdue_list.append(
                {
                    "loan": loan,
                    "borrower": borrower,
                    "balance": balance,
                }
            )

    return templates.TemplateResponse(
        "overdue_loans.html",
        {"request": request, "loans": overdue_list},
    )


# ----- Available funds -----
@app.get("/available-funds", response_class=HTMLResponse)
async def available_funds(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    loans_amount = total_money_lent(db, user)
    payments_amount = total_money_received(db, user)
    available = calculate_available_funds(db, user)

    return templates.TemplateResponse(
        "available_funds.html",
        {
            "request": request,
            "available": available,
            "loans_amount": loans_amount,
            "payments_amount": payments_amount,
        },
    )


# # ----- Scheduler (if used) -----
# @app.on_event("startup")
# async def startup_event():
#     scheduler.start()


# ----- Create tables -----
Base.metadata.create_all(bind=engine)
