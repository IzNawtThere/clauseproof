"""1-click exporters for ClauseProof: Excel (.xlsx), Word (.docx), and Executive Summary PDF."""

from __future__ import annotations

import base64
import io
from typing import Any

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.shared import Inches, Pt, RGBColor
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape as xml_escape

from .models import ABSTENTION_TEXT, utc_now_iso

# Editorial Warm-Ivory & Ink Palette
_HEX_HEADER = "1F2937"
_HEX_IVORY = "FAF7F2"
_HEX_WARM_ALT = "F5F0E6"
_HEX_BORDER = "DDD4C4"
_HEX_ABSTAIN_BG = "FDECEC"
_HEX_ABSTAIN_FG = "991B1B"
_HEX_STALE_BG = "FFF7E6"
_HEX_STALE_FG = "9A5B13"
_HEX_VERIFIED_BG = "ECFDF3"
_HEX_VERIFIED_FG = "1B5E3A"


def _format_citations_compact(q: dict[str, Any]) -> str:
    cits = q.get("citations") or []
    if not cits:
        return "None (Abstained — Assigned to SME)"
    lines = []
    for c in cits:
        fresh = str(c.get("freshness_status", "fresh")).upper()
        lines.append(
            f"{c.get('citation_label', '[1]')} {c.get('document_title', '')} "
            f"({c.get('section_path', '')}, Verified {c.get('verified_at', '')} · {fresh})"
        )
    return "\n".join(lines)


def _format_status_badge(q: dict[str, Any]) -> str:
    st = q.get("status", "pending")
    if st == "abstained":
        return f"ABSTAINED — SME: {q.get('assigned_sme') or 'Unassigned'}"
    if st == "needs_refresh":
        return "VERIFIED (STALE SOURCE — REFRESH RECOMMENDED)"
    if st == "sme_resolved":
        return f"SME RESOLVED ({q.get('assigned_sme') or 'Reviewer'})"
    if st == "answered":
        return "VERIFIED WITH CITATIONS"
    return st.upper()


def _style_cell(cell, *, bold=False, fg="1A1917", bg=None, wrap=True):
    cell.font = Font(name="Calibri", size=10, bold=bold, color=fg)
    if bg:
        cell.fill = PatternFill(start_color=bg, end_color=bg, fill_type="solid")
    cell.alignment = Alignment(vertical="top", wrap_text=wrap)
    thin = Side(border_style="thin", color=_HEX_BORDER)
    cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)


def _populate_audit_appendix_sheet(wb: openpyxl.Workbook, questionnaire: dict[str, Any]) -> None:
    sheet_name = "ClauseProof Audit Appendix"
    if sheet_name in wb.sheetnames:
        del wb[sheet_name]
    ws = wb.create_sheet(title=sheet_name)
    ws.views.sheetView[0].showGridLines = True

    headers = [
        "Ref ID",
        "Section",
        "Status",
        "Assigned SME",
        "Citation Marker",
        "Citation Code",
        "Source Document",
        "Section / Page / Row",
        "Verified Date",
        "Freshness",
        "Verbatim Quoted Excerpt",
    ]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        _style_cell(ws.cell(row=1, column=col_idx), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
    ws.freeze_panes = "A2"

    row_cursor = 2
    for q in questionnaire.get("questions", []):
        cits = q.get("citations") or []
        if not cits:
            vals = [
                q.get("external_id", ""),
                q.get("section_name", ""),
                _format_status_badge(q),
                q.get("assigned_sme", ""),
                "—",
                "—",
                "—",
                "—",
                "—",
                "MISSING",
                q.get("abstention_reason") or ABSTENTION_TEXT,
            ]
            ws.append(vals)
            for c_i in range(1, len(vals) + 1):
                _style_cell(ws.cell(row=row_cursor, column=c_i), fg=_HEX_ABSTAIN_FG, bg=_HEX_ABSTAIN_BG)
            row_cursor += 1
        else:
            for cit in cits:
                fresh = str(cit.get("freshness_status", "fresh")).upper()
                bg = _HEX_STALE_BG if fresh == "STALE" else _HEX_IVORY
                fg = _HEX_STALE_FG if fresh == "STALE" else "1A1917"
                vals = [
                    q.get("external_id", ""),
                    q.get("section_name", ""),
                    _format_status_badge(q),
                    q.get("assigned_sme", ""),
                    cit.get("citation_label", ""),
                    cit.get("citation_code", ""),
                    cit.get("document_title", ""),
                    cit.get("section_path", ""),
                    cit.get("verified_at", ""),
                    fresh,
                    cit.get("quoted_excerpt", ""),
                ]
                ws.append(vals)
                for c_i in range(1, len(vals) + 1):
                    _style_cell(ws.cell(row=row_cursor, column=c_i), fg=fg, bg=bg)
                row_cursor += 1

    widths = [12, 22, 26, 24, 14, 14, 28, 28, 14, 14, 58]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def export_questionnaire_xlsx(questionnaire: dict[str, Any]) -> bytes:
    """Export answered questionnaire to clean Excel (.xlsx), preserving original workbook when possible."""
    raw_b64 = (questionnaire.get("raw_file_b64") or "").strip()
    source_format = (questionnaire.get("source_format") or "").lower()
    questions = questionnaire.get("questions", [])

    if raw_b64 and source_format == "xlsx" and any(q.get("sheet_name") and q.get("row_index") for q in questions):
        raw_bytes = base64.b64decode(raw_b64)
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes))

        # Track added citation/status columns per sheet
        extra_cols_by_sheet: dict[str, tuple[int, int]] = {}
        for q in questions:
            sname = q.get("sheet_name")
            r_idx = q.get("row_index")
            a_col = q.get("answer_col_index")
            if not sname or not r_idx or not a_col or sname not in wb.sheetnames:
                continue
            ws = wb[sname]
            if sname not in extra_cols_by_sheet:
                # Find header row above first question row (best effort)
                header_row = max(1, int(r_idx) - 1)
                for cand_r in range(1, min(15, int(r_idx))):
                    row_vals = [str(ws.cell(row=cand_r, column=c).value or "").lower() for c in range(1, ws.max_column + 1)]
                    if any("question" in v or "requirement" in v or "control" in v for v in row_vals):
                        header_row = cand_r
                        break
                cit_col = max(ws.max_column + 1, int(a_col) + 1)
                st_col = cit_col + 1
                ws.cell(row=header_row, column=cit_col, value="ClauseProof Citations & Provenance")
                ws.cell(row=header_row, column=st_col, value="Verification Status & SME")
                _style_cell(ws.cell(row=header_row, column=cit_col), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
                _style_cell(ws.cell(row=header_row, column=st_col), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
                if not ws.cell(row=header_row, column=int(a_col)).value:
                    ws.cell(row=header_row, column=int(a_col), value="ClauseProof Response")
                    _style_cell(ws.cell(row=header_row, column=int(a_col)), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
                ws.column_dimensions[get_column_letter(int(a_col))].width = max(
                    ws.column_dimensions[get_column_letter(int(a_col))].width or 0, 52
                )
                ws.column_dimensions[get_column_letter(cit_col)].width = 44
                ws.column_dimensions[get_column_letter(st_col)].width = 30
                extra_cols_by_sheet[sname] = (cit_col, st_col)

            cit_col, st_col = extra_cols_by_sheet[sname]
            st = q.get("status", "pending")
            if st == "abstained":
                fg, bg = _HEX_ABSTAIN_FG, _HEX_ABSTAIN_BG
            elif st == "needs_refresh":
                fg, bg = _HEX_STALE_FG, _HEX_STALE_BG
            else:
                fg, bg = "1A1917", _HEX_VERIFIED_BG

            ans_cell = ws.cell(row=int(r_idx), column=int(a_col), value=q.get("answer_text") or ABSTENTION_TEXT)
            cit_cell = ws.cell(row=int(r_idx), column=cit_col, value=_format_citations_compact(q))
            st_cell = ws.cell(row=int(r_idx), column=st_col, value=_format_status_badge(q))
            _style_cell(ans_cell, fg=fg, bg=bg)
            _style_cell(cit_cell, fg="1A1917", bg=_HEX_IVORY)
            _style_cell(st_cell, bold=True, fg=fg, bg=bg)

        _populate_audit_appendix_sheet(wb, questionnaire)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    # Build clean standalone 3-tab workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Questionnaire Responses"
    ws.views.sheetView[0].showGridLines = True

    headers = [
        "Ref ID",
        "Section",
        "Question",
        "Grounded Response",
        "Inline Source Citations",
        "Verification Status",
        "Assigned SME",
        "Reviewer Approved",
    ]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        _style_cell(ws.cell(row=1, column=col_idx), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
    ws.freeze_panes = "A2"

    for row_idx, q in enumerate(questions, start=2):
        st = q.get("status", "pending")
        if st == "abstained":
            fg, bg = _HEX_ABSTAIN_FG, _HEX_ABSTAIN_BG
        elif st == "needs_refresh":
            fg, bg = _HEX_STALE_FG, _HEX_STALE_BG
        else:
            fg, bg = "1A1917", (_HEX_IVORY if row_idx % 2 == 0 else _HEX_WARM_ALT)

        row_vals = [
            q.get("external_id", ""),
            q.get("section_name", ""),
            q.get("question_text", ""),
            q.get("answer_text") or ABSTENTION_TEXT,
            _format_citations_compact(q),
            _format_status_badge(q),
            q.get("assigned_sme", "") or "—",
            "Approved" if q.get("reviewer_approved") else "Pending Review",
        ]
        ws.append(row_vals)
        for col_idx in range(1, len(row_vals) + 1):
            is_bold = col_idx in (1, 6)
            cell_bg = _HEX_VERIFIED_BG if (col_idx == 6 and st == "answered") else bg
            cell_fg = _HEX_VERIFIED_FG if (col_idx == 6 and st == "answered") else fg
            _style_cell(ws.cell(row=row_idx, column=col_idx), bold=is_bold, fg=cell_fg, bg=cell_bg)

    widths = [12, 22, 46, 56, 44, 28, 24, 18]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    _populate_audit_appendix_sheet(wb, questionnaire)

    # SME Action Queue tab
    ws_sme = wb.create_sheet(title="SME Action Queue")
    sme_headers = ["Ref ID", "Section", "Question", "Gap / Reason", "Assigned SME", "SME Resolution Notes"]
    ws_sme.append(sme_headers)
    for col_idx in range(1, len(sme_headers) + 1):
        _style_cell(ws_sme.cell(row=1, column=col_idx), bold=True, fg="FFFFFF", bg=_HEX_HEADER)
    ws_sme.freeze_panes = "A2"
    sme_rows = [q for q in questions if q.get("status") in ("abstained", "needs_refresh")]
    for r_i, q in enumerate(sme_rows, start=2):
        vals = [
            q.get("external_id", ""),
            q.get("section_name", ""),
            q.get("question_text", ""),
            q.get("abstention_reason") or "Cited evidence exceeded freshness review cycle.",
            q.get("assigned_sme") or "Compliance Lead",
            q.get("sme_notes", ""),
        ]
        ws_sme.append(vals)
        is_abs = q.get("status") == "abstained"
        for c_i in range(1, len(vals) + 1):
            _style_cell(
                ws_sme.cell(row=r_i, column=c_i),
                fg=_HEX_ABSTAIN_FG if is_abs else _HEX_STALE_FG,
                bg=_HEX_ABSTAIN_BG if is_abs else _HEX_STALE_BG,
            )
    for i, w in enumerate([12, 22, 48, 42, 24, 34], start=1):
        ws_sme.column_dimensions[get_column_letter(i)].width = w

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def export_questionnaire_docx(questionnaire: dict[str, Any]) -> bytes:
    """Export answered questionnaire to editorial Word (.docx), filling original tables when applicable."""
    raw_b64 = (questionnaire.get("raw_file_b64") or "").strip()
    source_format = (questionnaire.get("source_format") or "").lower()
    questions = questionnaire.get("questions", [])

    if (
        raw_b64
        and source_format == "docx"
        and any(q.get("table_index") is not None and q.get("row_index") is not None for q in questions)
    ):
        doc = docx.Document(io.BytesIO(base64.b64decode(raw_b64)))
        for q in questions:
            t_idx = q.get("table_index")
            r_idx = q.get("row_index")
            a_col = q.get("answer_col_index")
            if t_idx is None or r_idx is None or a_col is None:
                continue
            if t_idx < len(doc.tables) and r_idx < len(doc.tables[t_idx].rows):
                row = doc.tables[t_idx].rows[r_idx]
                if a_col < len(row.cells):
                    cit_summary = _format_citations_compact(q)
                    if q.get("status") == "abstained":
                        cell_text = f"{ABSTENTION_TEXT}\n[Assigned SME: {q.get('assigned_sme') or 'Compliance Lead'}]"
                    else:
                        cell_text = f"{q.get('answer_text', '')}\n\nSources:\n{cit_summary}"
                    row.cells[a_col].text = cell_text
        doc.add_page_break()
    else:
        doc = docx.Document()

    # Editorial Brief Masthead & Summary
    title_p = doc.add_heading(f"ClauseProof Verified Response Brief: {questionnaire.get('title', 'Questionnaire')}", level=1)
    for run in title_p.runs:
        run.font.color.rgb = RGBColor(0x1A, 0x19, 0x17)

    meta_p = doc.add_paragraph()
    meta_p.add_run(
        f"Client: {questionnaire.get('client_name') or 'Prospective Enterprise Buyer'}  |  "
        f"Source File: {questionnaire.get('source_filename', '')}  |  "
        f"Generated: {utc_now_iso()}\n"
        f"Total Questions: {questionnaire.get('question_count', len(questions))}  |  "
        f"Verified Cited: {questionnaire.get('answered_count', 0)}  |  "
        f"Abstained (Assigned to SME): {questionnaire.get('abstained_count', 0)}  |  "
        f"Stale Source Warnings: {questionnaire.get('stale_citation_count', 0)}"
    ).font.size = Pt(10)

    current_sec = None
    for q in questions:
        sec = q.get("section_name") or "General"
        if sec != current_sec:
            current_sec = sec
            doc.add_heading(sec, level=2)

        q_head = doc.add_paragraph()
        r_id = q_head.add_run(f"[{q.get('external_id', '')}] ")
        r_id.bold = True
        r_id.font.color.rgb = RGBColor(0x1E, 0x3A, 0x5F)
        r_qt = q_head.add_run(q.get("question_text", ""))
        r_qt.bold = True

        ans_p = doc.add_paragraph()
        st = q.get("status", "pending")
        if st == "abstained":
            r_ans = ans_p.add_run(f"{ABSTENTION_TEXT}")
            r_ans.bold = True
            r_ans.font.color.rgb = RGBColor(0x99, 0x1B, 0x1B)
            detail_p = doc.add_paragraph()
            detail_r = detail_p.add_run(
                f"Assigned SME: {q.get('assigned_sme') or 'Compliance Lead'} — "
                f"{q.get('abstention_reason') or 'Supporting evidence not found in verified library.'}"
            )
            detail_r.italic = True
            detail_r.font.size = Pt(9.5)
        else:
            ans_p.add_run(q.get("answer_text") or "")
            for cit in q.get("citations") or []:
                cit_p = doc.add_paragraph()
                cit_p.paragraph_format.left_indent = Inches(0.28)
                lbl = cit_p.add_run(
                    f"{cit.get('citation_label', '[1]')} {cit.get('document_title', '')} · "
                    f"{cit.get('section_path', '')} (Verified {cit.get('verified_at', '')}, "
                    f"{str(cit.get('freshness_status', 'fresh')).upper()}): "
                )
                lbl.bold = True
                lbl.font.size = Pt(9)
                lbl.font.color.rgb = (
                    RGBColor(0x9A, 0x5B, 0x13)
                    if cit.get("freshness_status") == "stale"
                    else RGBColor(0x1B, 0x5E, 0x3A)
                )
                quote_r = cit_p.add_run(f'"{cit.get("quoted_excerpt", "")}"')
                quote_r.italic = True
                quote_r.font.size = Pt(9)

    doc.add_heading("Provenance & Verification Register", level=2)
    table = doc.add_table(rows=1, cols=5)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for idx, text in enumerate(("Ref", "Status", "Source Document", "Section / Provenance", "Verified Date")):
        hdr[idx].text = text
        for p in hdr[idx].paragraphs:
            for run in p.runs:
                run.bold = True
                run.font.size = Pt(9)

    for q in questions:
        cits = q.get("citations") or []
        if not cits:
            row_cells = table.add_row().cells
            row_cells[0].text = str(q.get("external_id", ""))
            row_cells[1].text = f"ABSTAINED ({q.get('assigned_sme') or 'SME'})"
            row_cells[2].text = "—"
            row_cells[3].text = q.get("abstention_reason") or ABSTENTION_TEXT
            row_cells[4].text = "—"
        else:
            for cit in cits:
                row_cells = table.add_row().cells
                row_cells[0].text = f"{q.get('external_id', '')} {cit.get('citation_label', '')}"
                row_cells[1].text = str(cit.get("freshness_status", "fresh")).upper()
                row_cells[2].text = str(cit.get("document_title", ""))
                row_cells[3].text = str(cit.get("section_path", ""))
                row_cells[4].text = str(cit.get("verified_at", ""))

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def export_executive_summary_pdf(questionnaire: dict[str, Any]) -> bytes:
    """Generate a crisp legal-editorial Executive Summary & Evidence Audit PDF."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=f"ClauseProof Executive Summary - {questionnaire.get('title', 'Questionnaire')}",
    )

    styles = getSampleStyleSheet()
    s_eyebrow = ParagraphStyle(
        "CPEyebrow", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8,
        textColor=colors.HexColor("#7C2D12"), spaceAfter=4,
    )
    s_title = ParagraphStyle(
        "CPTitle", parent=styles["Heading1"], fontName="Times-Bold", fontSize=19,
        leading=23, textColor=colors.HexColor("#1A1917"), spaceAfter=6,
    )
    s_meta = ParagraphStyle(
        "CPMeta", parent=styles["Normal"], fontName="Helvetica", fontSize=9,
        leading=13, textColor=colors.HexColor("#5C564E"), spaceAfter=12,
    )
    s_h2 = ParagraphStyle(
        "CPH2", parent=styles["Heading2"], fontName="Times-Bold", fontSize=13,
        leading=16, textColor=colors.HexColor("#1A1917"), spaceBefore=12, spaceAfter=6,
    )
    s_q = ParagraphStyle(
        "CPQ", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9.5,
        leading=13, textColor=colors.HexColor("#1E3A5F"), spaceBefore=6, spaceAfter=2,
    )
    s_ans = ParagraphStyle(
        "CPAns", parent=styles["Normal"], fontName="Helvetica", fontSize=9.2,
        leading=13, textColor=colors.HexColor("#1A1917"), spaceAfter=3,
    )
    s_abstain = ParagraphStyle(
        "CPAbstain", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9.2,
        leading=13, textColor=colors.HexColor("#991B1B"), spaceAfter=3,
    )
    s_cit = ParagraphStyle(
        "CPCit", parent=styles["Normal"], fontName="Helvetica-Oblique", fontSize=8.3,
        leading=11.5, leftIndent=14, textColor=colors.HexColor("#4B453D"), spaceAfter=3,
    )
    s_cell = ParagraphStyle(
        "CPCell", parent=styles["Normal"], fontName="Helvetica", fontSize=8.2,
        leading=10.5, textColor=colors.HexColor("#1A1917"),
    )

    questions = questionnaire.get("questions", [])
    total_q = len(questions)
    answered_q = sum(1 for q in questions if q.get("status") in ("answered", "sme_resolved"))
    stale_q = sum(1 for q in questions if q.get("status") == "needs_refresh")
    abstained_q = sum(1 for q in questions if q.get("status") == "abstained")
    approved_q = sum(1 for q in questions if q.get("reviewer_approved"))
    coverage_pct = round(((answered_q + stale_q) / total_q) * 100, 1) if total_q else 0.0

    story: list[Any] = [
        Paragraph("CLAUSEPROOF · ZERO-HALLUCINATION AUDIT EXECUTIVE SUMMARY", s_eyebrow),
        Paragraph(xml_escape(str(questionnaire.get("title", "Security & RFP Questionnaire"))), s_title),
        Paragraph(
            xml_escape(
                f"Client: {questionnaire.get('client_name') or 'Prospective Buyer'}  |  "
                f"Source: {questionnaire.get('source_filename', '')}  |  Generated: {utc_now_iso()}"
            ),
            s_meta,
        ),
    ]

    # KPI Summary Strip
    kpi_data = [
        ["Total Questions", "Evidence Coverage", "Cited & Fresh", "Stale Warnings", "Abstained -> SME", "Reviewer Signed Off"],
        [str(total_q), f"{coverage_pct}%", str(answered_q), str(stale_q), str(abstained_q), f"{approved_q}/{total_q}"],
    ]
    kpi_table = Table(kpi_data, colWidths=[1.1 * inch, 1.25 * inch, 1.1 * inch, 1.15 * inch, 1.25 * inch, 1.3 * inch])
    kpi_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#FAF7F2")),
            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 1), (-1, 1), 11),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDD4C4")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ])
    )
    story.append(kpi_table)
    story.append(Spacer(1, 10))

    # SME Abstention & Refresh Queue
    action_items = [q for q in questions if q.get("status") in ("abstained", "needs_refresh")]
    if action_items:
        story.append(Paragraph("SME Escalation & Freshness Action Register", s_h2))
        sme_rows = [["Ref", "Action Required", "Assigned SME", "Question & Missing Proof"]]
        for q in action_items:
            badge = "ABSTAINED" if q.get("status") == "abstained" else "STALE SOURCE"
            detail = f"{q.get('question_text', '')}\n({q.get('abstention_reason') or 'Evidence review cycle elapsed'})"
            sme_rows.append([
                Paragraph(xml_escape(str(q.get("external_id", ""))), s_cell),
                Paragraph(f"<b>{badge}</b>", s_cell),
                Paragraph(xml_escape(str(q.get("assigned_sme") or "Compliance Lead")), s_cell),
                Paragraph(xml_escape(detail), s_cell),
            ])
        sme_tbl = Table(sme_rows, colWidths=[0.65 * inch, 1.05 * inch, 1.65 * inch, 3.8 * inch], repeatRows=1)
        sme_tbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#7C2D12")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#FDF6F6")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5D5D5")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ])
        )
        story.append(sme_tbl)
        story.append(Spacer(1, 10))

    # Full Question & Margin Provenance Digest
    story.append(Paragraph("Grounded Questionnaire Digest & Inline Provenance", s_h2))
    for q in questions:
        story.append(
            Paragraph(
                f"{xml_escape(str(q.get('external_id', '')))} · {xml_escape(str(q.get('section_name', '')))} — "
                f"{xml_escape(str(q.get('question_text', '')))}",
                s_q,
            )
        )
        if q.get("status") == "abstained":
            story.append(
                Paragraph(
                    f"{xml_escape(ABSTENTION_TEXT)} (Assigned: {xml_escape(str(q.get('assigned_sme') or 'SME'))})",
                    s_abstain,
                )
            )
        else:
            story.append(Paragraph(xml_escape(str(q.get("answer_text") or "")), s_ans))
            for cit in q.get("citations") or []:
                cit_line = (
                    f"<b>{xml_escape(str(cit.get('citation_label', '[1]')))} "
                    f"{xml_escape(str(cit.get('document_title', '')))}</b> · "
                    f"{xml_escape(str(cit.get('section_path', '')))} "
                    f"(Verified {xml_escape(str(cit.get('verified_at', '')))} · "
                    f"{xml_escape(str(cit.get('freshness_status', 'fresh')).upper())}): "
                    f"\"{xml_escape(str(cit.get('quoted_excerpt', '')))}\""
                )
                story.append(Paragraph(cit_line, s_cit))

    doc.build(story)
    return buf.getvalue()
