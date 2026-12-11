"""Round-trip tests for 1-click Excel (.xlsx), Word (.docx), and Executive Summary PDF exports."""

from __future__ import annotations

import io

import docx
import openpyxl
from pypdf import PdfReader

from clauseproof.exporters import (
    export_executive_summary_pdf,
    export_questionnaire_docx,
    export_questionnaire_xlsx,
)
from clauseproof.models import ABSTENTION_TEXT
from clauseproof.questionnaire_parser import parse_questionnaire_upload
from clauseproof.storage import ClauseProofStore


def test_export_xlsx_in_place_preserves_workbook_and_adds_audit_appendix(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    res = store.load_sample_packet(use_claude=False)
    qnr_full = store.get_questionnaire(res["questionnaire"]["id"], include_raw_b64=True)

    xlsx_bytes = export_questionnaire_xlsx(qnr_full)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))

    assert "Security & Compliance RFP" in wb.sheetnames
    assert "ClauseProof Audit Appendix" in wb.sheetnames

    ws = wb["Security & Compliance RFP"]
    # Headers added cleanly
    headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    assert "Vendor Response" in headers
    assert "ClauseProof Citations & Provenance" in headers
    assert "Verification Status & SME" in headers

    # Row 2 (SEC-01) populated with [1] citation; Row 10 (REG-01) populated with explicit abstention
    sec_resp = str(ws.cell(row=2, column=4).value)
    assert "[1]" in sec_resp
    reg_resp = str(ws.cell(row=10, column=4).value)
    assert ABSTENTION_TEXT in reg_resp

    # Audit appendix has verbatim quotes
    app_ws = wb["ClauseProof Audit Appendix"]
    assert app_ws.max_row >= 11


def test_export_docx_in_place_table_and_editorial_brief(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    store.load_sample_packet(use_claude=False)

    # Create a real buyer .docx questionnaire containing a 4-column table
    in_doc = docx.Document()
    in_doc.add_heading("Buyer Vendor Security Assessment", level=1)
    tbl = in_doc.add_table(rows=3, cols=4)
    tbl.rows[0].cells[0].text = "ID"
    tbl.rows[0].cells[1].text = "Domain"
    tbl.rows[0].cells[2].text = "Question"
    tbl.rows[0].cells[3].text = "Vendor Response"

    tbl.rows[1].cells[0].text = "Q-01"
    tbl.rows[1].cells[1].text = "Cryptography"
    tbl.rows[1].cells[2].text = "How is data encrypted at rest using AES-256 and KMS?"
    tbl.rows[1].cells[3].text = ""

    tbl.rows[2].cells[0].text = "Q-02"
    tbl.rows[2].cells[1].text = "Healthcare"
    tbl.rows[2].cells[2].text = "Will you sign a HIPAA Business Associate Agreement (BAA)?"
    tbl.rows[2].cells[3].text = ""

    buf = io.BytesIO()
    in_doc.save(buf)
    raw_docx = buf.getvalue()

    parsed = parse_questionnaire_upload("Buyer_VSA.docx", raw_docx)
    qnr = store.create_and_answer_questionnaire(parsed, client_name="Buyer Corp", raw_bytes=raw_docx)
    qnr_full = store.get_questionnaire(qnr["id"], include_raw_b64=True)

    exported_docx = export_questionnaire_docx(qnr_full)
    out_doc = docx.Document(io.BytesIO(exported_docx))

    # First table populated in-place
    assert "[1]" in out_doc.tables[0].rows[1].cells[3].text
    assert ABSTENTION_TEXT in out_doc.tables[0].rows[2].cells[3].text
    # Appendix table added
    assert len(out_doc.tables) >= 2


def test_export_executive_summary_pdf_readable_text(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    res = store.load_sample_packet(use_claude=False)
    qnr_full = store.get_questionnaire(res["questionnaire"]["id"], include_raw_b64=True)

    pdf_bytes = export_executive_summary_pdf(qnr_full)
    assert pdf_bytes.startswith(b"%PDF")

    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 1
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "CLAUSEPROOF" in full_text
    assert "Acme Commercial Bank" in full_text
    assert ABSTENTION_TEXT in full_text
    assert "HarborVault Information Security Policy" in full_text
