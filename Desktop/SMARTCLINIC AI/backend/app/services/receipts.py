from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _money(amount_paise: int) -> str:
    return f"INR {amount_paise / 100:,.2f}"


def render_receipt(
    *,
    invoice_no: str,
    visit_code: str,
    patient_code: str,
    patient_name: str,
    charges: list[dict[str, object]],
    total_paise: int,
    method: str,
    reference: str | None,
    paid_at: str,
) -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Receipt {invoice_no}",
        author="SmartClinic",
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph("SmartClinic", styles["Title"]),
        Paragraph("Payment receipt", styles["Heading2"]),
        Spacer(1, 8),
        Paragraph(f"Invoice: {escape(invoice_no)}", styles["BodyText"]),
        Paragraph(f"Visit: {escape(visit_code)}", styles["BodyText"]),
        Paragraph(f"Patient: {escape(patient_name)} ({escape(patient_code)})", styles["BodyText"]),
        Paragraph(f"Paid: {escape(paid_at)}", styles["BodyText"]),
        Spacer(1, 14),
    ]
    rows: list[list[str]] = [["Description", "Qty", "Unit price", "Amount"]]
    for charge in charges:
        quantity = int(charge["qty"])
        unit_price = int(charge["unit_price_paise"])
        rows.append(
            [
                escape(str(charge["description"])),
                str(quantity),
                _money(unit_price),
                _money(quantity * unit_price),
            ]
        )
    rows.append(["Total", "", "", _money(total_paise)])
    table = Table(rows, colWidths=[90 * mm, 18 * mm, 34 * mm, 34 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#edf3f5")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#23313b")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d8dee2")),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.extend(
        [
            table,
            Spacer(1, 14),
            Paragraph(f"Payment method: {escape(method.upper())}", styles["BodyText"]),
            Paragraph(f"Reference: {escape(reference or '—')}", styles["BodyText"]),
        ]
    )
    document.build(story)
    return buffer.getvalue()
