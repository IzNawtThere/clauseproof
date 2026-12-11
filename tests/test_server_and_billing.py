"""End-to-end HTTP API dispatch tests + Paddle MoR webhook HMAC & 2-click self-serve cancel."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

from clauseproof.models import ABSTENTION_TEXT, STATEMENT_DESCRIPTOR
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


def test_paddle_billing_webhook_hmac_and_two_click_cancel(tmp_path, monkeypatch):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    hmac_key = "unit-test-hmac"
    monkeypatch.setenv("PADDLE_WEBHOOK_SECRET", hmac_key)

    # Checkout Growth ($299/mo)
    st, _, raw = dispatch_request(
        "POST",
        "/api/billing/checkout",
        json.dumps({"plan_id": "growth", "customer_email": "sec@acme.io"}).encode("utf-8"),
        store,
    )
    assert st == 200
    chk = json.loads(raw)
    assert chk["plan"]["price_usd"] == 299
    assert chk["statement_descriptor"] == STATEMENT_DESCRIPTOR

    # Tampered Paddle webhook rejected
    evt_body = json.dumps({
        "event_id": "evt_001",
        "event_type": "subscription.activated",
        "data": {
            "id": "sub_live_999",
            "customer_id": "ctm_123",
            "status": "active",
            "next_billed_at": "2027-01-11T00:00:00Z",
            "custom_data": {"plan_id": "scale"},
        },
    }).encode("utf-8")
    st_bad, _, _ = dispatch_request(
        "POST",
        "/api/billing/paddle/webhook",
        evt_body,
        store,
        headers={"Paddle-Signature": "ts=1700000000;h1=deadbeef"},
    )
    assert st_bad == 401

    # Valid HMAC signature accepted + idempotent replay
    ts = "1733900000"
    sig = hmac.new(hmac_key.encode("utf-8"), f"{ts}:".encode("utf-8") + evt_body, hashlib.sha256).hexdigest()
    st_ok, _, raw_ok = dispatch_request(
        "POST",
        "/api/billing/paddle/webhook",
        evt_body,
        store,
        headers={"Paddle-Signature": f"ts={ts};h1={sig}"},
    )
    assert st_ok == 200
    data_ok = json.loads(raw_ok)
    assert data_ok["subscription"]["plan_id"] == "scale"
    assert data_ok["subscription"]["price_usd"] == 599

    st_dup, _, raw_dup = dispatch_request(
        "POST",
        "/api/billing/paddle/webhook",
        evt_body,
        store,
        headers={"Paddle-Signature": f"ts={ts};h1={sig}"},
    )
    assert st_dup == 200
    assert json.loads(raw_dup)["duplicate"] is True

    # 2-click self-serve cancel & renewal notice preview
    st_c, _, raw_c = dispatch_request(
        "POST",
        "/api/billing/cancel",
        json.dumps({"action": "cancel"}).encode("utf-8"),
        store,
    )
    assert st_c == 200
    assert json.loads(raw_c)["cancel_at_period_end"] is True

    st_r, _, raw_r = dispatch_request("GET", "/api/billing/renewal-notice-preview", b"", store)
    assert st_r == 200
    assert STATEMENT_DESCRIPTOR in json.loads(raw_r)["body"]
