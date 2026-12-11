"""Incoming questionnaire parser for Excel (.xlsx), CSV, Word (.docx), and pasted text.

Preserves sheet names, row numbers, table indices, and answer column coordinates so
1-click export can populate the buyer's original spreadsheet or Word table cleanly.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

import docx
import openpyxl

from .models import ParsedQuestion

_Q_HEADER_HINTS = ("question", "requirement", "control", "prompt", "criteria", "item", "inquiry", "ask")
_ID_HEADER_HINTS = ("id", "ref", "#", "code", "num", "no.", "item #")
_SEC_HEADER_HINTS = ("section", "domain", "category", "topic", "area", "group")
_ANS_HEADER_HINTS = ("vendor response", "response", "answer", "reply", "vendor answer", "explanation")


@dataclass
class ParsedQuestionnaire:
    title: str
    source_filename: str
    source_format: str
    questions: list[ParsedQuestion]


def _detect_expected_format(q_text: str) -> str:
    low = q_text.lower().strip()
    if re.match(r"^(do|does|is|are|have|has|can|will|would|did)\b", low):
        return "yes_no_explain"
    return "free_text"


def _match_header_col(headers: list[str], hints: tuple[str, ...]) -> int | None:
    lowered = [h.strip().lower() for h in headers]
    for hint in hints:
        for idx, h in enumerate(lowered):
            if h == hint:
                return idx
    for hint in hints:
        for idx, h in enumerate(lowered):
            if hint in h and len(h) < 48:
                return idx
    return None


def _is_meaningful_question(text: str) -> bool:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) < 10:
        return False
    low = clean.lower()
    if low in {"question", "questions", "requirement", "n/a", "tbd", "example"}:
        return False
    return True


def _parse_xlsx(raw_bytes: bytes) -> list[ParsedQuestion]:
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    questions: list[ParsedQuestion] = []
    seq = 0

    for sheet in wb.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            continue

        header_row_idx: int | None = None
        headers: list[str] = []
        q_col: int | None = None
        id_col: int | None = None
        sec_col: int | None = None
        ans_col: int | None = None

        for r_idx, row in enumerate(rows[:15], start=1):
            vals = [str(c).strip() if c is not None else "" for c in row]
            if not any(vals):
                continue
            cand_q = _match_header_col(vals, _Q_HEADER_HINTS)
            if cand_q is not None:
                header_row_idx = r_idx
                headers = vals
                q_col = cand_q
                id_col = _match_header_col(vals, _ID_HEADER_HINTS)
                sec_col = _match_header_col(vals, _SEC_HEADER_HINTS)
                ans_col = _match_header_col(vals, _ANS_HEADER_HINTS)
                break

        if header_row_idx is None or q_col is None:
            continue

        if ans_col is None:
            ans_col = max(len(headers), q_col + 1)

        current_section = sheet.title
        for r_idx, row in enumerate(rows[header_row_idx:], start=header_row_idx + 1):
            vals = [str(c).strip() if c is not None else "" for c in row]
            if not any(vals):
                continue
            q_text = vals[q_col] if q_col < len(vals) else ""
            ext_id = vals[id_col] if (id_col is not None and id_col < len(vals)) else ""
            sec_val = vals[sec_col] if (sec_col is not None and sec_col < len(vals)) else ""

            # Detect banner/section divider row (e.g., only section or ID cell filled, no real question)
            if sec_val and not q_text:
                current_section = sec_val
                continue
            if not _is_meaningful_question(q_text):
                if ext_id and len(ext_id) > 6 and not any(vals[i] for i in range(len(vals)) if i != id_col):
                    current_section = ext_id
                continue

            if sec_val:
                current_section = sec_val
            seq += 1
            questions.append(
                ParsedQuestion(
                    seq_index=seq,
                    external_id=ext_id or f"Q{seq:02d}",
                    section_name=current_section or "General",
                    question_text=re.sub(r"\s+", " ", q_text).strip(),
                    expected_format=_detect_expected_format(q_text),
                    sheet_name=sheet.title,
                    row_index=r_idx,
                    answer_col_index=ans_col + 1,  # 1-based for openpyxl cell writing
                )
            )

    return questions


def _parse_csv(raw_bytes: bytes) -> list[ParsedQuestion]:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    rows = list(csv.reader(io.StringIO(text), dialect=dialect))
    if not rows:
        return []

    header_idx = 0
    q_col: int | None = None
    id_col: int | None = None
    sec_col: int | None = None

    for idx, row in enumerate(rows[:10]):
        vals = [c.strip() for c in row]
        cand_q = _match_header_col(vals, _Q_HEADER_HINTS)
        if cand_q is not None:
            header_idx = idx
            q_col = cand_q
            id_col = _match_header_col(vals, _ID_HEADER_HINTS)
            sec_col = _match_header_col(vals, _SEC_HEADER_HINTS)
            break

    if q_col is None:
        # Fallback: pick widest text column in first data rows
        q_col = 0
        if len(rows[0]) > 1:
            avg_lens = [
                sum(len(r[c]) for r in rows[1:8] if c < len(r))
                for c in range(len(rows[0]))
            ]
            q_col = max(range(len(avg_lens)), key=lambda i: avg_lens[i])

    questions: list[ParsedQuestion] = []
    seq = 0
    current_section = "General"
    for r_num, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        vals = [c.strip() for c in row]
        if not any(vals):
            continue
        q_text = vals[q_col] if q_col < len(vals) else ""
        if not _is_meaningful_question(q_text):
            continue
        ext_id = vals[id_col] if (id_col is not None and id_col < len(vals)) else ""
        sec_val = vals[sec_col] if (sec_col is not None and sec_col < len(vals)) else ""
        if sec_val:
            current_section = sec_val
        seq += 1
        questions.append(
            ParsedQuestion(
                seq_index=seq,
                external_id=ext_id or f"Q{seq:02d}",
                section_name=current_section,
                question_text=re.sub(r"\s+", " ", q_text).strip(),
                expected_format=_detect_expected_format(q_text),
                row_index=r_num,
            )
        )
    return questions


def _parse_docx(raw_bytes: bytes) -> list[ParsedQuestion]:
    doc = docx.Document(io.BytesIO(raw_bytes))
    questions: list[ParsedQuestion] = []
    seq = 0

    # 1. Inspect tables first (most structured RFP / SIG / Vendor Risk forms use tables)
    for t_idx, table in enumerate(doc.tables):
        if len(table.rows) < 2:
            continue
        headers = [re.sub(r"\s+", " ", c.text).strip() for c in table.rows[0].cells]
        q_col = _match_header_col(headers, _Q_HEADER_HINTS)
        if q_col is None:
            # Heuristic: check if column 1 or 0 contains '?' or numbered prompts
            for col_i in range(len(headers)):
                sample_cells = [table.rows[r].cells[col_i].text.strip() for r in range(1, min(6, len(table.rows)))]
                if any("?" in c or len(c) > 28 for c in sample_cells):
                    q_col = col_i
                    break
        if q_col is None:
            continue

        id_col = _match_header_col(headers, _ID_HEADER_HINTS)
        sec_col = _match_header_col(headers, _SEC_HEADER_HINTS)
        ans_col = _match_header_col(headers, _ANS_HEADER_HINTS)
        if ans_col is None and q_col + 1 < len(headers):
            ans_col = q_col + 1

        current_section = f"Table {t_idx + 1}"
        for r_idx in range(1, len(table.rows)):
            cells = [re.sub(r"\s+", " ", c.text).strip() for c in table.rows[r_idx].cells]
            q_text = cells[q_col] if q_col < len(cells) else ""
            if not _is_meaningful_question(q_text):
                continue
            ext_id = cells[id_col] if (id_col is not None and id_col < len(cells)) else ""
            sec_val = cells[sec_col] if (sec_col is not None and sec_col < len(cells)) else ""
            if sec_val:
                current_section = sec_val
            seq += 1
            questions.append(
                ParsedQuestion(
                    seq_index=seq,
                    external_id=ext_id or f"Q{seq:02d}",
                    section_name=current_section,
                    question_text=q_text,
                    expected_format=_detect_expected_format(q_text),
                    table_index=t_idx,
                    row_index=r_idx,
                    answer_col_index=ans_col,
                )
            )

    # 2. If no table questions found, extract narrative / numbered questions from paragraphs
    if not questions:
        current_section = "General"
        for para in doc.paragraphs:
            txt = re.sub(r"\s+", " ", para.text).strip()
            if not txt:
                continue
            style_name = (para.style.name if para.style else "") or ""
            if "Heading" in style_name and not txt.endswith("?"):
                current_section = txt
                continue
            m = re.match(r"^(?:(Q?\d+(?:\.\d+)*)[.):\s-]+)(.+)$", txt)
            if m and _is_meaningful_question(m.group(2)):
                seq += 1
                questions.append(
                    ParsedQuestion(
                        seq_index=seq,
                        external_id=m.group(1),
                        section_name=current_section,
                        question_text=m.group(2).strip(),
                        expected_format=_detect_expected_format(m.group(2)),
                    )
                )
            elif txt.endswith("?") and _is_meaningful_question(txt):
                seq += 1
                questions.append(
                    ParsedQuestion(
                        seq_index=seq,
                        external_id=f"Q{seq:02d}",
                        section_name=current_section,
                        question_text=txt,
                        expected_format=_detect_expected_format(txt),
                    )
                )

    return questions


def parse_pasted_questions(raw_text: str) -> list[ParsedQuestion]:
    questions: list[ParsedQuestion] = []
    seq = 0
    current_section = "General"

    for raw_line in raw_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        sec_m = re.match(r"^(?:#{1,3}\s+|section\s*[:\-]\s*)(.+)$", line, re.I)
        if sec_m and not line.endswith("?"):
            current_section = sec_m.group(1).strip()
            continue

        # Strip optional leading numbering or bullet: "1.", "Q2:", "[SEC-03]", "-"
        m = re.match(r"^(?:[\-*•]\s+|\[?([A-Za-z]{1,6}-?\d+(?:\.\d+)?|Q?\d+(?:\.\d+)?)\]?[.):\-\s]+)(.+)$", line)
        if m:
            ext_id = (m.group(1) or "").strip()
            q_text = m.group(2).strip()
        else:
            ext_id = ""
            q_text = line

        if not _is_meaningful_question(q_text):
            continue
        seq += 1
        questions.append(
            ParsedQuestion(
                seq_index=seq,
                external_id=ext_id or f"Q{seq:02d}",
                section_name=current_section,
                question_text=q_text,
                expected_format=_detect_expected_format(q_text),
            )
        )
    return questions


def parse_questionnaire_upload(
    filename: str,
    raw_bytes: bytes,
    *,
    title: str = "",
) -> ParsedQuestionnaire:
    if not raw_bytes:
        raise ValueError(f"Uploaded questionnaire `{filename}` is empty.")

    ext = Path(filename).suffix.lower()
    if ext == ".xlsx":
        fmt = "xlsx"
        questions = _parse_xlsx(raw_bytes)
    elif ext == ".csv":
        fmt = "csv"
        questions = _parse_csv(raw_bytes)
    elif ext == ".docx":
        fmt = "docx"
        questions = _parse_docx(raw_bytes)
    elif ext in {".txt", ".md"}:
        fmt = "paste"
        questions = parse_pasted_questions(raw_bytes.decode("utf-8-sig", errors="replace"))
    else:
        raise ValueError(
            f"Unsupported questionnaire format `{ext or filename}`. "
            "Upload Excel (.xlsx), CSV (.csv), Word (.docx), or TXT/Markdown."
        )

    if not questions:
        raise ValueError(
            f"No questionnaire rows or questions were detected in `{filename}`. "
            "Include a `Question` or `Requirement` column in Excel/CSV/Word tables, or numbered questions."
        )

    resolved_title = title.strip() or Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename
    return ParsedQuestionnaire(
        title=resolved_title,
        source_filename=filename,
        source_format=fmt,
        questions=questions,
    )
