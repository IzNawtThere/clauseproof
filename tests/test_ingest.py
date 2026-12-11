"""Tests for Verified Knowledge Library ingestion (PDF, DOCX, Markdown, CSV Q&A banks) and freshness."""

from __future__ import annotations

from datetime import date

import pytest

from clauseproof.ingest import ingest_library_file
from clauseproof.models import evaluate_freshness
from clauseproof.sample_data import (
    SAMPLE_CSV_QA_BANK,
    SAMPLE_MARKDOWN_POLICY,
    build_sample_privacy_docx_bytes,
    build_sample_soc2_pdf_bytes,
)
from clauseproof.storage import ClauseProofStore


def test_ingest_markdown_frontmatter_and_sections():
    doc = ingest_library_file(
        "infosec.md",
        SAMPLE_MARKDOWN_POLICY.encode("utf-8"),
    )
    assert doc.file_format == "markdown"
    assert doc.title == "HarborVault Information Security Policy v4.2"
    assert doc.owner_name == "Maya Chen (CISO)"
    assert doc.verified_at == "2026-10-15"
    assert len(doc.chunks) >= 4
    paths = [c.section_path for c in doc.chunks]
    assert any("1.1 Encryption at Rest" in p for p in paths)
    assert any("2.1 Single Sign-On" in p for p in paths)


def test_ingest_pdf_preserves_page_provenance():
    pdf_bytes = build_sample_soc2_pdf_bytes()
    doc = ingest_library_file(
        "soc2_report.pdf",
        pdf_bytes,
        title="SOC 2 Type II Summary",
        verified_at="2026-09-22",
    )
    assert doc.file_format == "pdf"
    assert len(doc.chunks) >= 1
    assert all(c.page_number is not None and c.page_number >= 1 for c in doc.chunks)
    assert any("SOC 2 TYPE II" in c.content.upper() for c in doc.chunks)


def test_ingest_docx_walks_headings_and_tables():
    docx_bytes = build_sample_privacy_docx_bytes()
    doc = ingest_library_file(
        "privacy_resilience.docx",
        docx_bytes,
        verified_at="2026-11-05",
    )
    assert doc.file_format == "docx"
    assert len(doc.chunks) >= 2
    combined = "\n".join(c.content for c in doc.chunks)
    assert "Standard Contractual Clauses" in combined
    assert "99.95%" in combined
    assert any("Business Continuity" in c.section_path for c in doc.chunks)


def test_ingest_csv_qa_bank_tracks_chunk_level_freshness(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    ing = ingest_library_file(
        "qa_bank.csv",
        SAMPLE_CSV_QA_BANK.encode("utf-8"),
        verified_at="2026-11-20",
        review_cycle_days=180,
    )
    stored = store.add_document(ing)
    assert stored["chunk_count"] == 3

    ref = date(2026, 12, 11)
    fetched = store.get_document(stored["id"], reference_date=ref)
    statuses = {c["row_number"]: c["freshness_status"] for c in fetched["chunks"]}
    assert statuses[2] == "fresh"   # 2026-11-20
    assert statuses[3] == "stale"   # 2025-02-10
    assert statuses[4] == "stale"   # 2025-02-10
    assert fetched["freshness_status"] == "stale"

    # Re-verify updates document and chunks to today
    reverified = store.reverify_document(stored["id"], verified_at="2026-12-10")
    assert reverified["freshness_counts"]["stale"] == 0
    assert reverified["freshness_status"] == "fresh"


def test_evaluate_freshness_windows():
    ref = date(2026, 12, 11)
    assert evaluate_freshness("2026-11-01", 180, ref)["freshness_status"] == "fresh"
    assert evaluate_freshness("2026-07-01", 180, ref)["freshness_status"] == "expiring_soon"
    assert evaluate_freshness("2026-01-01", 180, ref)["freshness_status"] == "stale"


def test_ingest_empty_raises():
    with pytest.raises(ValueError):
        ingest_library_file("empty.md", b"")
