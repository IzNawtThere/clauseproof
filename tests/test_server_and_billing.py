"""End-to-end HTTP API dispatch tests and verification that removed SaaS routes return 404."""

from __future__ import annotations

import base64
import json

from clauseproof.models import ABSTENTION_TEXT
from clauseproof.sample_data import SAMPLE_MARKDOWN_POLICY, build_sample_questionnaire_xlsx_bytes
from clauseproof.server import dispatch_request
from clauseproof.storage import ClauseProofStore


def test_end_to_end_http_workflow_and_exports(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")

    # 1. Health check
    st, _, raw = dispatch_request("GET", "/api/health", b"", store)
    assert st == 200
    assert json.loads(raw)["ok"] is True

    # 2. Upload library Markdown policy via API
    up_payload = json.dumps({
        "filename": "policy.md",
        "file_b64": base64.b64encode(SAMPLE_MARKDOWN_POLICY.encode("utf-8")).decode("ascii"),
        "verified_at": "2026-11-01",
    }).encode("utf-8")
    st, _, raw = dispatch_request("POST", "/api/library/upload", up_payload, store)
    assert st == 201
    doc = json.loads(raw)["document"]
    assert doc["chunk_count"] >= 4

    # 3. Upload incoming CSV questionnaire via API
    csv_q = (
        "ID,Section,Question\n"
        "Q1,Crypto,How is data encrypted at rest with AES-256 and KMS?\n"
        "Q2,Compliance,Will you sign a HIPAA BAA for ePHI?\n"
    ).encode("utf-8")
    q_payload = json.dumps({
        "filename": "vendor_q.csv",
        "file_b64": base64.b64encode(csv_q).decode("ascii"),
        "title": "Test Buyer CSV",
        "client_name": "Northstar Corp",
    }).encode("utf-8")
    st, _, raw = dispatch_request("POST", "/api/questionnaires/run", q_payload, store)
    assert st == 201
    qnr = json.loads(raw)["questionnaire"]
    assert qnr["question_count"] == 2
    assert qnr["answered_count"] == 1
    assert qnr["abstained_count"] == 1

    by_ref = {q["external_id"]: q for q in qnr["questions"]}
    assert "[1]" in by_ref["Q1"]["answer_text"]
    assert by_ref["Q2"]["answer_text"] == ABSTENTION_TEXT

    # 4. Export XLSX, DOCX, PDF over HTTP
    for fmt, prefix in (("xlsx", b"PK"), ("docx", b"PK"), ("pdf", b"%PDF")):
        st, hdrs, export_bytes = dispatch_request(
            "GET", f"/api/questionnaires/{qnr['id']}/export?format={fmt}", b"", store
        )
        assert st == 200
        assert export_bytes.startswith(prefix)
        assert f".{fmt}" in hdrs.get("Content-Disposition", "")

    # 5. Readiness checker endpoint
    st, _, chk_raw = dispatch_request(
        "POST",
        "/api/readiness/check",
        json.dumps({
            "filename": "Acme.xlsx",
            "file_b64": base64.b64encode(build_sample_questionnaire_xlsx_bytes()).decode("ascii"),
        }).encode("utf-8"),
        store,
    )
    assert st == 200
    assert json.loads(chk_raw)["question_count"] == 10


def test_removed_pricing_and_billing_routes_return_404(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")

    for method, route in (
        ("GET", "/pricing"),
        ("GET", "/billing"),
        ("GET", "/api/billing/status"),
        ("GET", "/api/billing/renewal-notice-preview"),
        ("POST", "/api/billing/checkout"),
        ("POST", "/api/billing/cancel"),
        ("POST", "/api/billing/paddle/webhook"),
        ("POST", "/webhooks/paddle"),
    ):
        st, _, _ = dispatch_request(method, route, b"", store)
        assert st == 404, f"Expected 404 for {method} {route}, got {st}"
