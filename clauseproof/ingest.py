"""Verified Knowledge Library ingestion for PDF, DOCX, Markdown, and CSV Q&A banks.

Every extracted chunk carries explicit provenance (section path, page or row number,
SHA-256 fingerprint, and chunk-level verification date) so answers can never cite a vague file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docx
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from .models import DEFAULT_REVIEW_CYCLE_DAYS, ParsedChunk, parse_iso_date, today_iso

MAX_CHUNK_CHARS = 850
MIN_CHUNK_CHARS = 120


@dataclass
class IngestedDocument:
    title: str
    filename: str
    file_format: str
    doc_category: str
    owner_name: str
    owner_email: str
    verified_at: str
    review_cycle_days: int
    sha256: str
    raw_summary: str
    chunks: list[ParsedChunk]


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "all", "any", "can", "will", "shall", "must",
    "our", "your", "their", "into", "over", "under", "within", "using", "used",
    "per", "via", "also", "such", "than", "then", "when", "where", "which",
}


def extract_keywords(text: str, limit: int = 16) -> str:
    tokens = re.findall(r"[a-z0-9][a-z0-9._-]{1,32}", text.lower())
    freq: dict[str, int] = {}
    for tok in tokens:
        if len(tok) < 2 or tok in _STOPWORDS:
            continue
        freq[tok] = freq.get(tok, 0) + 1
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))
    return ", ".join(k for k, _ in ranked[:limit])


def _split_long_block(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    clean = re.sub(r"\n{3,}", "\n\n", text.strip())
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0

    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append("\n\n".join(buf))
                buf = []
                buf_len = 0
            # Split long paragraph cleanly on sentence boundaries
            sentences = re.split(r"(?<=[.!?])\s+", para)
            s_buf: list[str] = []
            s_len = 0
            for sent in sentences:
                if s_len + len(sent) + 1 > max_chars and s_buf:
                    chunks.append(" ".join(s_buf))
                    s_buf = [sent]
                    s_len = len(sent)
                else:
                    s_buf.append(sent)
                    s_len += len(sent) + 1
            if s_buf:
                chunks.append(" ".join(s_buf))
            continue

        if buf_len + len(para) + 2 > max_chars and buf:
            chunks.append("\n\n".join(buf))
            buf = [para]
            buf_len = len(para)
        else:
            buf.append(para)
            buf_len += len(para) + 2

    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def _detect_format(filename: str, content_type: str = "") -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf" or "pdf" in content_type.lower():
        return "pdf"
    if ext in {".docx"} or "wordprocessingml" in content_type.lower():
        return "docx"
    if ext in {".csv"} or "csv" in content_type.lower():
        return "csv"
    if ext in {".md", ".markdown"}:
        return "markdown"
    return "text"


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    text = raw_text.lstrip("\ufeff")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return {}, text
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, min(len(lines), 40)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    body = "\n".join(lines[end_idx + 1 :])
    return meta, body


def _looks_like_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 95:
        return False
    if re.match(r"^(?:§|\d+(?:\.\d+)*[.)]?|section\s+\d+)\s+[A-Z]", s, re.I):
        return True
    if s.isupper() and len(s.split()) <= 8 and any(c.isalpha() for c in s):
        return True
    return False


def _ingest_markdown_or_text(
    raw_text: str,
    default_verified_at: str,
) -> tuple[dict[str, str], list[ParsedChunk]]:
    meta, body = _parse_frontmatter(raw_text)
    doc_verified = (
        parse_iso_date(meta.get("verified_at"), fallback=default_verified_at).isoformat()
        if meta.get("verified_at")
        else default_verified_at
    )

    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = []
    current_path = "General Overview"
    current_lines: list[str] = []

    for line in body.splitlines():
        m = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", line)
        if m:
            if current_lines and "\n".join(current_lines).strip():
                sections.append((current_path, current_lines))
            level = len(m.group(1))
            title = m.group(2).strip()
            heading_stack = [h for h in heading_stack if h[0] < level]
            heading_stack.append((level, title))
            current_path = " › ".join(h[1] for h in heading_stack)
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines and "\n".join(current_lines).strip():
        sections.append((current_path, current_lines))

    if not sections and body.strip():
        sections = [("Document Body", body.splitlines())]

    chunks: list[ParsedChunk] = []
    idx = 0
    for sec_path, sec_lines in sections:
        block = "\n".join(sec_lines).strip()
        if not block:
            continue
        for piece in _split_long_block(block):
            idx += 1
            chunks.append(
                ParsedChunk(
                    chunk_index=idx,
                    section_path=sec_path,
                    content=piece,
                    verified_at=doc_verified,
                    keywords=extract_keywords(f"{sec_path} {piece}"),
                )
            )
    return meta, chunks


def _ingest_pdf(raw_bytes: bytes, default_verified_at: str) -> list[ParsedChunk]:
    reader = PdfReader(io.BytesIO(raw_bytes))
    chunks: list[ParsedChunk] = []
    idx = 0
    last_heading = ""

    for page_num, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

        # Group lines into heading-delimited sections while joining soft line wraps
        sections: list[tuple[str, str]] = []
        current_heading = last_heading or f"Page {page_num}"
        para_lines: list[str] = []

        for ln in raw_lines:
            if _looks_like_heading(ln) and not ln.endswith("."):
                if para_lines:
                    sections.append((current_heading, " ".join(para_lines)))
                    para_lines = []
                current_heading = ln.strip()
                last_heading = current_heading
            else:
                para_lines.append(ln)

        if para_lines:
            sections.append((current_heading, " ".join(para_lines)))

        for sec_label, body in sections:
            section_path = (
                f"Page {page_num} · {sec_label}"
                if sec_label != f"Page {page_num}"
                else f"Page {page_num}"
            )
            for piece in _split_long_block(body):
                idx += 1
                chunks.append(
                    ParsedChunk(
                        chunk_index=idx,
                        section_path=section_path,
                        page_number=page_num,
                        content=piece,
                        verified_at=default_verified_at,
                        keywords=extract_keywords(f"{section_path} {piece}"),
                    )
                )
    return chunks


def _iter_docx_blocks(doc: docx.document.Document):
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def _ingest_docx(raw_bytes: bytes, default_verified_at: str) -> list[ParsedChunk]:
    doc = docx.Document(io.BytesIO(raw_bytes))
    heading_stack: list[tuple[int, str]] = []
    current_path = "Document Body"
    sections: list[tuple[str, list[str]]] = []
    buf: list[str] = []

    for block in _iter_docx_blocks(doc):
        if isinstance(block, Paragraph):
            txt = block.text.strip()
            if not txt:
                continue
            style_name = (block.style.name if block.style else "") or ""
            m = re.match(r"Heading\s*(\d+)", style_name, re.I)
            if m or _looks_like_heading(txt):
                if buf:
                    sections.append((current_path, buf))
                    buf = []
                level = int(m.group(1)) if m else 2
                heading_stack = [h for h in heading_stack if h[0] < level]
                heading_stack.append((level, txt))
                current_path = " › ".join(h[1] for h in heading_stack)
            else:
                buf.append(txt)
        elif isinstance(block, Table):
            rows_text: list[str] = []
            headers: list[str] = []
            for r_idx, row in enumerate(block.rows):
                cells = [re.sub(r"\s+", " ", c.text).strip() for c in row.cells]
                if not any(cells):
                    continue
                if r_idx == 0:
                    headers = cells
                    rows_text.append(" | ".join(cells))
                else:
                    if headers and len(headers) == len(cells):
                        pairs = [f"{h}: {v}" for h, v in zip(headers, cells) if v]
                        rows_text.append("; ".join(pairs))
                    else:
                        rows_text.append(" | ".join(cells))
            if rows_text:
                buf.append("\n".join(rows_text))

    if buf:
        sections.append((current_path, buf))

    chunks: list[ParsedChunk] = []
    idx = 0
    for sec_path, items in sections:
        combined = "\n\n".join(items).strip()
        if not combined:
            continue
        for piece in _split_long_block(combined):
            idx += 1
            chunks.append(
                ParsedChunk(
                    chunk_index=idx,
                    section_path=sec_path,
                    content=piece,
                    verified_at=default_verified_at,
                    keywords=extract_keywords(f"{sec_path} {piece}"),
                )
            )
    return chunks


def _pick_col(fieldnames: list[str], candidates: tuple[str, ...]) -> str | None:
    lowered = {f.strip().lower(): f for f in fieldnames if f}
    for cand in candidates:
        for key, orig in lowered.items():
            if cand == key or cand in key:
                return orig
    return None


def _ingest_csv_qa_bank(raw_bytes: bytes, default_verified_at: str) -> list[ParsedChunk]:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    fieldnames = list(reader.fieldnames or [])
    if not fieldnames:
        return []

    q_col = _pick_col(fieldnames, ("question", "prompt", "control", "requirement", "topic"))
    a_col = _pick_col(fieldnames, ("answer", "response", "evidence", "statement", "policy"))
    sec_col = _pick_col(fieldnames, ("section", "category", "domain", "control_family", "group"))
    date_col = _pick_col(fieldnames, ("verified_at", "last_verified", "verified", "updated_at", "date"))
    src_col = _pick_col(fieldnames, ("source", "reference", "citation", "policy_ref"))
    owner_col = _pick_col(fieldnames, ("owner", "sme", "author"))

    chunks: list[ParsedChunk] = []
    idx = 0
    for row_num, row in enumerate(reader, start=2):
        q_val = (row.get(q_col) or "").strip() if q_col else ""
        a_val = (row.get(a_col) or "").strip() if a_col else ""
        if not q_val and not a_val:
            # Fallback: concatenate all non-empty columns
            pairs = [f"{k}: {v.strip()}" for k, v in row.items() if v and v.strip()]
            if not pairs:
                continue
            content = "\n".join(pairs)
            sec_label = f"Row {row_num}"
        else:
            parts = []
            if q_val:
                parts.append(f"Question: {q_val}")
            if a_val:
                parts.append(f"Verified Answer: {a_val}")
            if src_col and (row.get(src_col) or "").strip():
                parts.append(f"Source Reference: {row[src_col].strip()}")
            if owner_col and (row.get(owner_col) or "").strip():
                parts.append(f"SME Owner: {row[owner_col].strip()}")
            content = "\n".join(parts)
            sec_val = (row.get(sec_col) or "").strip() if sec_col else ""
            sec_label = f"Row {row_num} · {sec_val}" if sec_val else f"Row {row_num}"

        row_verified = default_verified_at
        if date_col and (row.get(date_col) or "").strip():
            row_verified = parse_iso_date(row[date_col], fallback=default_verified_at).isoformat()

        idx += 1
        chunks.append(
            ParsedChunk(
                chunk_index=idx,
                section_path=sec_label,
                row_number=row_num,
                content=content,
                verified_at=row_verified,
                keywords=extract_keywords(f"{sec_label} {content}"),
            )
        )
    return chunks


def ingest_library_file(
    filename: str,
    raw_bytes: bytes,
    *,
    title: str = "",
    doc_category: str = "security_policy",
    owner_name: str = "Security & Compliance Team",
    owner_email: str = "",
    verified_at: str = "",
    review_cycle_days: int = DEFAULT_REVIEW_CYCLE_DAYS,
    content_type: str = "",
) -> IngestedDocument:
    """Parse a PDF, DOCX, Markdown, or CSV Q&A bank into provenance-tagged chunks."""
    if not raw_bytes:
        raise ValueError(f"Uploaded file `{filename}` is empty.")

    fmt = _detect_format(filename, content_type)
    sha = hashlib.sha256(raw_bytes).hexdigest()
    default_ver = parse_iso_date(verified_at, fallback=today_iso()).isoformat()
    resolved_title = title.strip() or Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename
    resolved_cycle = max(1, int(review_cycle_days or DEFAULT_REVIEW_CYCLE_DAYS))

    meta: dict[str, str] = {}
    if fmt == "pdf":
        chunks = _ingest_pdf(raw_bytes, default_ver)
    elif fmt == "docx":
        chunks = _ingest_docx(raw_bytes, default_ver)
    elif fmt == "csv":
        chunks = _ingest_csv_qa_bank(raw_bytes, default_ver)
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        meta, chunks = _ingest_markdown_or_text(text, default_ver)

    if meta:
        if not title.strip() and meta.get("title"):
            resolved_title = meta["title"]
        if not verified_at.strip() and meta.get("verified_at"):
            default_ver = parse_iso_date(meta["verified_at"], fallback=default_ver).isoformat()
        if owner_name == "Security & Compliance Team" and meta.get("owner"):
            owner_name = meta["owner"]
        if doc_category == "security_policy" and meta.get("category"):
            doc_category = meta["category"]
        if meta.get("review_cycle_days") and str(meta["review_cycle_days"]).isdigit():
            resolved_cycle = max(1, int(meta["review_cycle_days"]))

    if not chunks:
        raise ValueError(
            f"No readable text chunks could be extracted from `{filename}` ({fmt}). "
            "If this is a scanned image-only PDF, run OCR or upload searchable PDF/DOCX/MD/CSV."
        )

    first_excerpt = chunks[0].content.replace("\n", " ")[:220].strip()
    summary = f"{len(chunks)} verified chunks extracted from {fmt.upper()}. Lead excerpt: {first_excerpt}"

    return IngestedDocument(
        title=resolved_title,
        filename=filename,
        file_format=fmt,
        doc_category=doc_category,
        owner_name=owner_name.strip() or "Security & Compliance Team",
        owner_email=owner_email.strip(),
        verified_at=default_ver,
        review_cycle_days=resolved_cycle,
        sha256=sha,
        raw_summary=summary,
        chunks=chunks,
    )
