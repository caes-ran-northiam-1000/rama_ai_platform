"""Deterministic PDF + DOCX fixture generation for RG-D.2.3-A."""
import sys
from pathlib import Path


def make_pdf(out: str, img: str) -> None:
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=14)
    pdf.cell(0, 10, "Newton Field Report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=11)
    pdf.multi_cell(0, 6,
        "Sir Isaac Newton formulated the laws of motion and universal "
        "gravitation. This PDF pairs extractable text with an embedded "
        "record image on a known page.")
    pdf.image(img, x=10, y=60, w=60)
    pdf.set_y(130)
    pdf.cell(0, 8, "Figure 1: Newton portrait (embedded)", new_x="LMARGIN",
             new_y="NEXT")
    pdf.output(out)


def make_docx(out: str, img: str) -> None:
    import docx
    d = docx.Document()
    d.add_heading("Newton Notes", level=1)
    d.add_paragraph(
        "Newton's Principia (1687) unified celestial and terrestrial "
        "mechanics under universal gravitation.")
    d.add_table(rows=2, cols=2)
    d.tables[0].rows[0].cells[0].text = "Work"
    d.tables[0].rows[0].cells[1].text = "Year"
    d.tables[0].rows[1].cells[0].text = "Principia"
    d.tables[0].rows[1].cells[1].text = "1687"
    d.add_picture(img, width=docx.shared.Inches(2))
    d.add_paragraph("Diagram: force diagram from the record.")
    d.save(out)


if __name__ == "__main__":
    # argv: pdf_out pdf_img docx_out docx_img
    make_pdf(sys.argv[1], sys.argv[2])
    make_docx(sys.argv[3], sys.argv[4])
