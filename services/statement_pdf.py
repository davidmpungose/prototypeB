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


def generate_loan_statement(
    borrower,
    loan,
    payments,
    principal_due,
    interest_due,
):
    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()
    elements = []

    def money(value):
        return f"E {float(value or 0):,.2f}"

    elements.append(
        Paragraph("BOLEKA", styles["Title"])
    )

    elements.append(
        Paragraph("Loan Account Statement", styles["Heading2"])
    )

    elements.append(Spacer(1, 18))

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

    elements.append(Spacer(1, 18))

    summary = [
        ["Description", "Amount"],
        ["Original Loan", money(loan.amount)],
        [
            "Monthly Interest Rate",
            f"{float(loan.interest_rate) * 100:.2f}%"
        ],
        ["Loan Status", str(loan.status)],
        ["Principal Outstanding", money(principal_due)],
        ["Interest Outstanding", money(interest_due)],
        [
            "Total Outstanding",
            money(principal_due + interest_due)
        ],
    ]

    table = Table(summary, colWidths=[260, 230])

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17324D")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
    ]))

    elements.append(table)
    elements.append(Spacer(1, 24))

    elements.append(
        Paragraph("Payment History", styles["Heading2"])
    )

    payment_rows = [
        ["Date", "Payment", "Interest", "Principal"]
    ]

    for payment in payments:
        payment_rows.append([
            str(payment.date),
            money(payment.amount),
            money(payment.interest_portion),
            money(payment.principal_portion),
        ])

    if not payments:
        payment_rows.append([
            "No payments",
            "",
            "",
            "",
        ])

    payment_table = Table(
        payment_rows,
        colWidths=[100, 130, 130, 130],
        repeatRows=1
    )

    payment_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17324D")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))

    elements.append(payment_table)
    elements.append(Spacer(1, 20))

    elements.append(
        Paragraph(
            "Payments are allocated to outstanding interest first. "
            "Any remaining amount reduces principal. "
            "Monthly interest is calculated on the remaining principal.",
            styles["Normal"]
        )
    )

    document.build(elements)

    buffer.seek(0)

    return buffer
