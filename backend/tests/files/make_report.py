"""Makes report.pdf: ``uv run --with reportlab python tests/files/make_report.py``."""

from pathlib import Path

from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table

styles = getSampleStyleSheet()


def footer(canvas, document):
    canvas.setFont("Helvetica", 8)
    canvas.drawCentredString(297, 30, f"Acme internal - page {document.page}")


rows = [["Region", "Revenue", "Employees"], ["North", "1200", "14"], ["South", "950", "9"]]
filler = "The company kept its prices stable during the whole year, and hired carefully. " * 6
story = [
    Paragraph("Annual report", styles["Title"]),
    Paragraph("Summary", styles["Heading1"]),
    Paragraph("Revenue grew by twelve percent. " + filler, styles["BodyText"]),
    PageBreak(),
    Paragraph("Regions", styles["Heading1"]),
    Paragraph("The table compares both regions. " + filler, styles["BodyText"]),
    Spacer(1, 12),
    Table(rows, style=[("GRID", (0, 0), (-1, -1), 0.5, "black")], colWidths=120),
]
path = Path(__file__).with_name("report.pdf")
SimpleDocTemplate(str(path), title="Annual report", invariant=1).build(
    story, onFirstPage=footer, onLaterPages=footer
)
