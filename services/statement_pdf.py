from io import BytesIO
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from services.loan_engine import calculate_loan_state


def generate_loan_statement(
    borrower,
    loan,
    payments=None,
    principal_due=None,
    interest_due=None,
):

    state = calculate_loan_state(loan)

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=35,
        rightMargin=35,
        topMargin=35,
        bottomMargin=35
    )

    styles = getSampleStyleSheet()

    elements = []

    def fmt(value):
        return f"E {float(value):,.2f}"

    elements.append(
        Paragraph("BOLEKA", styles["Title"])
    )

    elements.append(
        Paragraph(
            "Loan Account Statement",
            styles["Heading2"]
        )
    )

    elements.append(Spacer(1, 15))

    elements.append(
        Paragraph(
            f"Statement Date: {date.today()}",
            styles["Normal"]
        )
    )

    elements.append(
        Paragraph(
            f"Borrower: {borrower.name}",
            styles["Normal"]
        )
    )

    elements.append(
        Paragraph(
            f"Loan Reference: {loan.id}",
            styles["Normal"]
        )
    )

    elements.append(
        Paragraph(
            f"Loan Date: {loan.date}",
            styles["Normal"]
        )
    )

    elements.append(Spacer(1, 20))

    summary = [
        ["Description", "Amount"],
        [
            "Original Loan",
            fmt(state["original_principal"])
        ],
        [
            "Monthly Interest Rate",
            f"{float(loan.interest_rate) * 100:.2f}%"
        ],
        [
            "Original Principal Outstanding",
            fmt(state["principal_outstanding"])
        ],
        [
            "Capitalized Interest Outstanding",
            fmt(state["capitalized_interest_outstanding"])
        ],
        [
            "Current Interest Outstanding",
            fmt(state["current_interest_outstanding"])
        ],
        [
            "Total Outstanding Balance",
            fmt(state["total_outstanding"])
        ],
    ]

    summary_table = Table(
        summary,
        colWidths=[290, 205]
    )

    summary_table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            colors.HexColor("#14283F")
        ),
        (
            "TEXTCOLOR",
            (0, 0),
            (-1, 0),
            colors.white
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.3,
            colors.lightgrey
        ),
        (
            "PADDING",
            (0, 0),
            (-1, -1),
            8
        ),
    ]))

    elements.append(summary_table)

    elements.append(Spacer(1, 25))

    elements.append(
        Paragraph(
            "Transaction History",
            styles["Heading2"]
        )
    )

    transaction_rows = [
        [
            "Date",
            "Transaction",
            "Amount",
            "Interest",
            "Capitalized",
            "Principal"
        ]
    ]

    for event in state["events"]:

        event_type = event["type"]

        if event_type == "payment":

            transaction_rows.append([
                str(event["date"]),
                "Payment",
                fmt(event["amount"]),
                fmt(event["current_interest_paid"]),
                fmt(event["capitalized_interest_paid"]),
                fmt(event["principal_portion"])
            ])

        elif event_type == "capitalization":

            transaction_rows.append([
                str(event["date"]),
                "Capitalization",
                fmt(event["amount"]),
                "-",
                "-",
                "-"
            ])

        elif event_type == "interest":

            transaction_rows.append([
                str(event["date"]),
                "Interest Charge",
                fmt(event["amount"]),
                "-",
                "-",
                "-"
            ])

    transaction_table = Table(
        transaction_rows,
        colWidths=[75, 90, 85, 80, 85, 80],
        repeatRows=1
    )

    transaction_table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            colors.HexColor("#14283F")
        ),
        (
            "TEXTCOLOR",
            (0, 0),
            (-1, 0),
            colors.white
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.3,
            colors.lightgrey
        ),
        (
            "FONTSIZE",
            (0, 0),
            (-1, -1),
            7
        ),
        (
            "PADDING",
            (0, 0),
            (-1, -1),
            5
        ),
    ]))

    elements.append(transaction_table)

    elements.append(Spacer(1, 20))

    elements.append(
        Paragraph(
            "Repayment allocation: Current interest is "
            "settled first, followed by capitalized "
            "interest and then original principal. "
            "Unpaid interest is capitalized on each "
            "monthly loan anniversary.",
            styles["Normal"]
        )
    )

    document.build(elements)

    buffer.seek(0)

    return buffer
