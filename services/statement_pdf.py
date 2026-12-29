from io import BytesIO
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import (
    getSampleStyleSheet,
    ParagraphStyle,
)
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from services.loan_engine import calculate_loan_state


CENT = Decimal("0.01")

NAVY = colors.HexColor("#14283F")
LIGHT_BG = colors.HexColor("#F7F9FC")
BORDER = colors.HexColor("#DCE4EC")


def as_money(value):
    return Decimal(str(value or 0)).quantize(
        CENT,
        rounding=ROUND_HALF_UP
    )


def fmt(value):
    return f"E {as_money(value):,.2f}"


def generate_loan_statement(
    borrower,
    loan,
    payments=None,
    principal_due=None,
    interest_due=None,
):

    # =====================================
    # CALCULATE LOAN POSITION
    # =====================================

    state = calculate_loan_state(loan)

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=35,
        rightMargin=35,
        topMargin=35,
        bottomMargin=35,
    )

    styles = getSampleStyleSheet()

    # =====================================
    # PDF STYLES
    # =====================================

    title_style = ParagraphStyle(
        "BolekaTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=23,
        textColor=NAVY,
        spaceAfter=5,
    )

    section_style = ParagraphStyle(
        "BolekaSection",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=NAVY,
        spaceBefore=10,
        spaceAfter=10,
    )

    normal_style = ParagraphStyle(
        "BolekaNormal",
        parent=styles["Normal"],
        fontSize=9,
        leading=13,
    )

    header_style = ParagraphStyle(
        "BolekaHeader",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7,
        leading=9,
        textColor=colors.white,
    )

    cell_style = ParagraphStyle(
        "BolekaCell",
        parent=styles["Normal"],
        fontSize=7,
        leading=9,
    )

    elements = []

    # =====================================
    # DOCUMENT HEADER
    # =====================================

    elements.append(
        Paragraph("BOLEKA", title_style)
    )

    elements.append(
        Paragraph("Your Loan Statement", section_style)
    )

    elements.append(Spacer(1, 12))

    elements.append(
        Paragraph(
            f"Statement Date: {date.today()}",
            normal_style,
        )
    )

    elements.append(
        Paragraph(
            f"Customer: {escape(str(borrower.name))}",
            normal_style,
        )
    )

    elements.append(
        Paragraph(
            f"Loan Number: {loan.id}",
            normal_style,
        )
    )

    elements.append(
        Paragraph(
            f"Loan Start Date: {loan.date}",
            normal_style,
        )
    )

    elements.append(Spacer(1, 20))

    # =====================================
    # ACCOUNT SUMMARY
    # =====================================

    elements.append(
        Paragraph("Your Loan Summary", section_style)
    )

    summary = [
        ["Description", "Amount"],
        [
            "Amount Borrowed",
            fmt(state["original_principal"]),
        ],
        [
            "Monthly Interest Rate",
            f"{float(loan.interest_rate) * 100:.2f}%",
        ],
        [
            "Loan Amount Still Unpaid",
            fmt(state["principal_outstanding"]),
        ],
        [
            "Previous Unpaid Interest",
            fmt(state["capitalized_interest_outstanding"]),
        ],
        [
            "Current Unpaid Interest",
            fmt(state["current_interest_outstanding"]),
        ],
        [
            "TOTAL AMOUNT YOU OWE",
            fmt(state["total_outstanding"]),
        ],
    ]

    summary_table = Table(
        summary,
        colWidths=[300, 225],
        hAlign="LEFT",
    )

    summary_table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            NAVY,
        ),
        (
            "TEXTCOLOR",
            (0, 0),
            (-1, 0),
            colors.white,
        ),
        (
            "FONTNAME",
            (0, 0),
            (-1, 0),
            "Helvetica-Bold",
        ),
        (
            "BACKGROUND",
            (0, -1),
            (-1, -1),
            LIGHT_BG,
        ),
        (
            "FONTNAME",
            (0, -1),
            (-1, -1),
            "Helvetica-Bold",
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.3,
            BORDER,
        ),
        (
            "VALIGN",
            (0, 0),
            (-1, -1),
            "MIDDLE",
        ),
        (
            "LEFTPADDING",
            (0, 0),
            (-1, -1),
            9,
        ),
        (
            "RIGHTPADDING",
            (0, 0),
            (-1, -1),
            9,
        ),
        (
            "TOPPADDING",
            (0, 0),
            (-1, -1),
            9,
        ),
        (
            "BOTTOMPADDING",
            (0, 0),
            (-1, -1),
            9,
        ),
    ]))

    elements.append(summary_table)

    elements.append(Spacer(1, 22))

    # =====================================
    # TRANSACTION HISTORY
    # =====================================

    elements.append(
        Paragraph("Your Loan Activity", section_style)
    )

    elements.append(
        Paragraph(
            "This section shows how payments and interest "
            "changed your loan over time.",
            normal_style,
        )
    )

    elements.append(Spacer(1, 10))

    transaction_rows = [
        [
            Paragraph("Date", header_style),
            Paragraph("Activity", header_style),
            Paragraph("Amount", header_style),
            Paragraph("Interest Paid", header_style),
            Paragraph("Change to Loan Amount", header_style),
            Paragraph("Loan Amount After Activity", header_style),
        ]
    ]

    # =====================================
    # RUNNING INTEREST-BEARING BALANCE
    # =====================================

    running_principal = as_money(
        state["original_principal"]
    )

    for event in state["events"]:

        event_type = event["type"]

        amount = as_money(
            event.get("amount", 0)
        )

        interest_paid = Decimal("0.00")
        principal_change = Decimal("0.00")

        # ---------------------------------
        # MONTHLY INTEREST CHARGE
        # ---------------------------------

        if event_type == "interest":

            activity = "Monthly Interest Added"

            # Interest becomes payable immediately,
            # but does not yet increase the
            # interest-bearing loan amount.
            principal_change = Decimal("0.00")

        # ---------------------------------
        # UNPAID INTEREST CAPITALIZATION
        # ---------------------------------

        elif event_type == "capitalization":

            activity = "Unpaid Interest Added to Loan"

            # Unpaid interest increases the amount
            # used to calculate future interest.
            principal_change = amount

        # ---------------------------------
        # PAYMENT RECEIVED
        # ---------------------------------

        elif event_type == "payment":

            activity = "Payment Received"

            current_interest_paid = as_money(
                event["current_interest_paid"]
            )

            previous_interest_paid = as_money(
                event["capitalized_interest_paid"]
            )

            original_principal_paid = as_money(
                event["principal_portion"]
            )

            interest_paid = (
                current_interest_paid
                + previous_interest_paid
            )

            # Payments towards previous unpaid interest
            # and original principal reduce the
            # interest-bearing loan amount.
            principal_change = -(
                previous_interest_paid
                + original_principal_paid
            )

        else:
            continue

        # ---------------------------------
        # UPDATE RUNNING LOAN AMOUNT
        # ---------------------------------

        running_principal = as_money(
            running_principal + principal_change
        )

        if principal_change > 0:

            change_display = (
                "+" + fmt(principal_change)
            )

        elif principal_change < 0:

            change_display = (
                "-" + fmt(abs(principal_change))
            )

        else:

            change_display = "E 0.00"

        # ---------------------------------
        # ADD TRANSACTION ROW
        # ---------------------------------

        transaction_rows.append([
            Paragraph(
                escape(str(event["date"])),
                cell_style,
            ),
            Paragraph(
                escape(activity),
                cell_style,
            ),
            Paragraph(
                fmt(amount),
                cell_style,
            ),
            Paragraph(
                fmt(interest_paid)
                if event_type == "payment"
                else "-",
                cell_style,
            ),
            Paragraph(
                change_display,
                cell_style,
            ),
            Paragraph(
                fmt(running_principal),
                cell_style,
            ),
        ])

    # =====================================
    # VERIFY RUNNING PRINCIPAL
    # =====================================

    expected_principal = (
        as_money(state["principal_outstanding"])
        + as_money(
            state["capitalized_interest_outstanding"]
        )
    )

    if abs(
        running_principal - expected_principal
    ) > CENT:

        raise ValueError(
            "Statement running loan amount does not "
            "match the calculated loan state."
        )

    # =====================================
    # BUILD TRANSACTION TABLE
    # =====================================

    transaction_table = Table(
        transaction_rows,
        colWidths=[66, 124, 75, 75, 88, 97],
        repeatRows=1,
        hAlign="LEFT",
    )

    transaction_table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            NAVY,
        ),
        (
            "VALIGN",
            (0, 0),
            (-1, -1),
            "MIDDLE",
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.3,
            BORDER,
        ),
        (
            "ROWBACKGROUNDS",
            (0, 1),
            (-1, -1),
            [
                colors.white,
                LIGHT_BG,
            ],
        ),
        (
            "LEFTPADDING",
            (0, 0),
            (-1, -1),
            5,
        ),
        (
            "RIGHTPADDING",
            (0, 0),
            (-1, -1),
            5,
        ),
        (
            "TOPPADDING",
            (0, 0),
            (-1, -1),
            7,
        ),
        (
            "BOTTOMPADDING",
            (0, 0),
            (-1, -1),
            7,
        ),
    ]))

    elements.append(transaction_table)

    elements.append(Spacer(1, 22))

    # =====================================
    # EXPLANATION OF LOAN CALCULATIONS
    # =====================================

    elements.append(
        Paragraph(
            "Understanding Your Loan",
            section_style,
        )
    )

    explanation = [
        (
            "1. Monthly interest is charged when your "
            "loan begins and on each monthly anniversary."
        ),
        (
            "2. When you make a payment, Boleka first "
            "uses it to pay the interest you owe."
        ),
        (
            "3. If money remains after settling interest, "
            "it reduces the amount you originally borrowed."
        ),
        (
            "4. If interest remains unpaid on your monthly "
            "anniversary, it is added to the amount used "
            "to calculate future interest."
        ),
        (
            "5. The Change to Loan Amount column shows "
            "whether an activity increased or reduced "
            "your interest-bearing loan amount."
        ),
        (
            "6. The Loan Amount After Activity column "
            "shows the amount used to calculate future "
            "interest after that activity."
        ),
    ]

    for item in explanation:

        elements.append(
            Paragraph(
                escape(item),
                normal_style,
            )
        )

        elements.append(Spacer(1, 6))

    elements.append(Spacer(1, 12))

    # =====================================
    # IMPORTANT NOTE
    # =====================================

    elements.append(
        Paragraph(
            "<b>Important:</b> Your total amount owed "
            "includes your remaining loan amount and "
            "any interest that has not yet been paid. "
            "The amount used to calculate future interest "
            "may therefore differ from the total amount "
            "you currently owe.",
            normal_style,
        )
    )

    # =====================================
    # GENERATE PDF
    # =====================================

    document.build(elements)

    buffer.seek(0)

    return buffer
