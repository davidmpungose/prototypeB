import uuid
from datetime import datetime, date, timedelta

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
from models import (
    Borrower,
    Loan,
    Payment,
    Base,
    loan_balance,
    TransactionLog,
    User,
    principal_balance,
    interest_outstanding,
    total_balance
)
from services.loan_engine import (
    is_overdue,
    apply_monthly_interest,
    principal_balance,
    interest_outstanding,
    total_balance,
    update_loan_status
)
from scheduler import scheduler
import auth

app = FastAPI()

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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):

    name = name.strip()
    phone = phone.strip()
    id_number = id_number.strip().upper()

    # Validate required information
    if not name or not phone or not id_number:
        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "error": "All fields are required."
            },
            status_code=400
        )

    # Check whether ID number already exists
    existing_borrower = (
        db.query(Borrower)
        .filter(Borrower.id_number == id_number)
        .first()
    )

    if existing_borrower:
        return templates.TemplateResponse(
            "add_borrower.html",
            {
                "request": request,
                "error": (
                    "A borrower with this ID number "
                    "is already registered."
                )
            },
            status_code=409
        )

    # Create borrower
    borrower = Borrower(
        name=name,
        phone=phone,
        id_number=id_number,
        portal_token=uuid.uuid4().hex,
        user_id=user.id
    )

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
                "error": (
                    "This ID number is already registered "
                    "or the borrower could not be saved."
                )
            },
            status_code=409
        )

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

    # Update monthly interest on all loans
    for loan in loans:
        apply_monthly_interest(db, loan)

    # Retrieve payments
    payments = (
        db.query(Payment)
        .join(Loan, Payment.loan_id == Loan.id)
        .filter(Loan.borrower_id == borrower.id)
        .order_by(Payment.date.desc())
        .all()
    )

    # Calculate balances across all loans
    principal_due = sum(
        max(0, principal_balance(loan))
        for loan in loans
    )

    interest_due = sum(
        max(0, interest_outstanding(loan))
        for loan in loans
    )

    balance_due = principal_due + interest_due

    # Display the most recent loan
    active_loan = next(
        (
            loan for loan in loans
            if str(loan.status).lower() == "active"
        ),
        None
    )

    return templates.TemplateResponse(
        "customer_portal.html",
        {
            "request": request,
            "borrower": borrower,
            "loans": loans,
            "payments": payments,
            "active_loan": active_loan,
            "principal_balance": principal_due,
            "interest_outstanding": interest_due,
            "balance": balance_due,
        },
    )


@app.get("/customer/{portal_token}/summary")
async def customer_account_summary(
    portal_token: str,
    db: Session = Depends(get_db),
):

    # Find borrower
    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.portal_token == portal_token
        )
        .first()
    )

    if not borrower:
        raise HTTPException(
            status_code=404,
            detail="Customer account not found"
        )

    # Retrieve all loans belonging to borrower
    loans = (
        db.query(Loan)
        .filter(
            Loan.borrower_id == borrower.id
        )
        .order_by(Loan.id.desc())
        .all()
    )

    # Update monthly interest
    for loan in loans:
        apply_monthly_interest(db, loan)

    # Retrieve payment history
    payments = (
        db.query(Payment)
        .join(
            Loan,
            Payment.loan_id == Loan.id
        )
        .filter(
            Loan.borrower_id == borrower.id
        )
        .order_by(
            Payment.date.desc(),
            Payment.id.desc()
        )
        .all()
    )

    # Calculate balances for each loan
    loan_summaries = []

    total_principal = 0
    total_interest = 0

    for loan in loans:

        loan_principal = max(
            0,
            principal_balance(loan)
        )

        loan_interest = max(
            0,
            interest_outstanding(loan)
        )

        loan_total = loan_principal + loan_interest

        total_principal += loan_principal
        total_interest += loan_interest

        loan_summaries.append({
            "id": loan.id,
            "status": loan.status,
            "monthly_interest_rate": round(
                float(loan.interest_rate) * 100,
                2
            ),
            "original_amount": round(
                float(loan.amount),
                2
            ),
            "principal_balance": round(
                float(loan_principal),
                2
            ),
            "interest_outstanding": round(
                float(loan_interest),
                2
            ),
            "total_balance": round(
                float(loan_total),
                2
            ),
        })

    # Return current account information
    return {

        "principal_balance": round(
            float(total_principal),
            2
        ),

        "interest_outstanding": round(
            float(total_interest),
            2
        ),

        "balance": round(
            float(total_principal + total_interest),
            2
        ),

        "loans": loan_summaries,

        "payments": [
            {
                "id": payment.id,
                "loan_id": payment.loan_id,
                "date": str(payment.date),
                "amount": round(
                    float(payment.amount),
                    2
                ),
                "interest_portion": round(
                    float(payment.interest_portion or 0),
                    2
                ),
                "principal_portion": round(
                    float(payment.principal_portion or 0),
                    2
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

    borrower_id = int(form["borrower_id"])
    amount = float(form["amount"])
    interest_rate = float(form["interest_rate"]) / 100
    date_obj = datetime.strptime(form["date"], "%Y-%m-%d").date()

    loan = Loan(
        borrower_id=borrower_id,
        amount=amount,
        date=date_obj,
        status="Active",
        interest_rate=interest_rate,
        user_id=user.id,
    )

    db.add(loan)
    db.commit()
    db.refresh(loan)

    return RedirectResponse("/loans", status_code=303)


@app.get("/loans/{loan_id}", response_class=HTMLResponse)
async def loan_detail(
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

    # Apply any monthly interest due
    apply_monthly_interest(db, loan)

    borrower = (
        db.query(Borrower)
        .filter(
            Borrower.id == loan.borrower_id
        )
        .first()
    )

    payments = (
        db.query(Payment)
        .filter(
            Payment.loan_id == loan.id
        )
        .order_by(Payment.date.desc())
        .all()
    )

    principal_outstanding = principal_balance(loan)

    interest_due = interest_outstanding(loan)

    balance = total_balance(loan)

    money_received = sum(
        p.amount
        for p in payments
    )

    update_loan_status(db, loan)

    return templates.TemplateResponse(
        "loan_detail.html",
        {
            "request": request,
            "loan": loan,
            "borrower": borrower,
            "payments": payments,

            "money_received": money_received,

            "principal_balance": principal_outstanding,

            "interest_outstanding": interest_due,

            "balance": balance,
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
    db: Session = Depends(get_db)
):
    form = await request.form()

    loan_id = int(form["loan_id"])
    payment_amount = float(form["amount"])
    payment_date = datetime.strptime(
        form["date"],
        "%Y-%m-%d"
    ).date()

    loan = (
        db.query(Loan)
        .filter(Loan.id == loan_id)
        .first()
    )

    if not loan:
        return HTMLResponse(
            "Loan not found",
            status_code=404
        )

    # Apply any monthly interest that has accrued
    apply_monthly_interest(db, loan)

    # Outstanding interest
    outstanding_interest = max(
        0,
        loan.interest_accrued - loan.interest_paid
    )

    # ==========================
    # Allocate payment
    # Interest first
    # Principal second
    # ==========================

    interest_portion = 0
    principal_portion = 0

    if payment_amount <= outstanding_interest:

        interest_portion = payment_amount

        principal_portion = 0

    else:

        interest_portion = outstanding_interest

        principal_portion = (
            payment_amount
            - outstanding_interest
        )

    # Update loan interest paid

    loan.interest_paid += interest_portion

    payment = Payment(
        loan_id=loan.id,
        amount=payment_amount,
        date=payment_date,
        principal_portion=principal_portion,
        interest_portion=interest_portion
    )

    db.add(payment)

    db.commit()

    # Refresh loan status

    update_loan_status(db, loan)

    # Transaction Log

    log = TransactionLog(
        type="payment",
        loan_id=loan.id,
        amount=payment_amount,
        date=payment_date
    )

    db.add(log)

    db.commit()

    return RedirectResponse(
        url=f"/loans/{loan.id}",
        status_code=303
    )

# ----- Overdue loans -----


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
