"""Tests for grounded answering, mandatory inline citations, prompt-cached Claude, and SME abstention."""

from __future__ import annotations

import json

from clauseproof.models import ABSTENTION_TEXT, ParsedQuestion
from clauseproof.questionnaire_parser import ParsedQuestionnaire
from clauseproof.storage import ClauseProofStore


def test_sample_packet_grounded_citations_stale_and_abstentions(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    res = store.load_sample_packet(use_claude=False)
    qnr = res["questionnaire"]

    assert qnr["question_count"] == 10
    assert qnr["abstained_count"] == 2
    assert qnr["stale_citation_count"] >= 1
    assert qnr["answered_count"] >= 6

    by_ref = {q["external_id"]: q for q in qnr["questions"]}

    # Grounded questions must carry inline [1] markers and verbatim quoted excerpts
    for ref in ("SEC-01", "SEC-02", "AUD-01", "VUL-01", "PRV-01", "BCP-01", "INC-01"):
        item = by_ref[ref]
        assert item["status"] == "answered", f"{ref} unexpectedly had status {item['status']}"
        assert "[1]" in item["answer_text"], f"{ref} missing inline [1] citation"
        assert len(item["citations"]) >= 1
        for cit in item["citations"]:
            assert len(cit["quoted_excerpt"]) >= 16

    # CHG-01 cites the 2025-02-10 CSV row => flagged as stale / needs_refresh
    chg = by_ref["CHG-01"]
    assert chg["status"] == "needs_refresh"
    assert any(c["freshness_status"] == "stale" for c in chg["citations"])

    # Unsupported regulated/government asks MUST abstain explicitly
    for missing_ref in ("REG-01", "GOV-01"):
        miss = by_ref[missing_ref]
        assert miss["status"] == "abstained"
        assert miss["answer_text"] == ABSTENTION_TEXT
        assert miss["citations"] == []
        assert miss["assigned_sme"] != ""


def test_claude_prompt_caching_and_adversarial_anti_hallucination_guard(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    store.load_sample_packet(use_claude=False)

    # Pick real chunk IDs from indexed documents
    chunks = store.get_active_chunks()
    enc_chunk = next(c for c in chunks if "AES-256-GCM" in c["content"])
    soc_chunk = next(c for c in chunks if "SOC 2 Type II" in c["content"])

    captured_requests = []

    def fake_claude_transport(url, headers, payload):
        captured_requests.append({"url": url, "headers": headers, "payload": payload})
        # Verify prompt caching is enabled on system prompt
        assert payload["system"][0]["cache_control"] == {"type": "ephemeral"}

        # Parse the question IDs passed into user prompt
        user_msg = payload["messages"][0]["content"][0]["text"]
        qids = []
        for line in user_msg.splitlines():
            if line.startswith("### QUESTION_ID: "):
                qids.append(line.split("|")[0].replace("### QUESTION_ID: ", "").strip())

        # Craft responses:
        # Q1: legitimate verbatim citation
        # Q2: adversarial hallucinated chunk_id -> verifier MUST force abstention!
        # Q3: adversarial HIPAA answer citing SOC 2 chunk (no HIPAA mention) -> verifier MUST force abstention!
        # Q4: adversarial fabricated quote -> verifier MUST force abstention!
        answers = []
        for idx, qid in enumerate(qids):
            if idx == 0:
                answers.append({
                    "question_id": qid,
                    "decision": "ANSWER",
                    "answer_text": "All customer data is encrypted at rest using AES-256-GCM with 90-day KMS key rotation [1].",
                    "citations": [{
                        "marker": "[1]",
                        "chunk_id": enc_chunk["id"],
                        "quoted_excerpt": "encrypted at rest using AES-256-GCM with per-tenant data encryption keys (DEKs) wrapped by AWS KMS customer-managed root keys.",
                    }],
                })
            elif idx == 1:
                answers.append({
                    "question_id": qid,
                    "decision": "ANSWER",
                    "answer_text": "Yes, we hold PCI-DSS Level 1 certification [1].",
                    "citations": [{
                        "marker": "[1]",
                        "chunk_id": "chk_does_not_exist",
                        "quoted_excerpt": "PCI-DSS Level 1 AOC verified annually.",
                    }],
                })
            elif idx == 2:
                answers.append({
                    "question_id": qid,
                    "decision": "ANSWER",
                    "answer_text": "Yes, we maintain SOC 1 SSAE 18 Type II compliance [1].",
                    "citations": [{
                        "marker": "[1]",
                        "chunk_id": soc_chunk["id"],
                        "quoted_excerpt": "HarborVault Cloud maintains an unqualified SOC 2 Type II attestation audited annually",
                    }],
                })
            else:
                answers.append({
                    "question_id": qid,
                    "decision": "ANSWER",
                    "answer_text": "Yes, we hold $50M cyber insurance [1].",
                    "citations": [{
                        "marker": "[1]",
                        "chunk_id": soc_chunk["id"],
                        "quoted_excerpt": "HarborVault maintains a $50M cyber liability policy with Chubb.",
                    }],
                })

        return {
            "content": [{"type": "text", "text": json.dumps({"answers": answers})}],
            "usage": {
                "input_tokens": 900,
                "output_tokens": 220,
                "cache_creation_input_tokens": 450,
                "cache_read_input_tokens": 1100,
            },
        }

    pq = ParsedQuestionnaire(
        title="Adversarial Audit Check",
        source_filename="adversarial.csv",
        source_format="csv",
        questions=[
            ParsedQuestion(1, "Q1", "Crypto", "How is data encrypted at rest with AES-256?"),
            ParsedQuestion(2, "Q2", "Compliance", "Do you hold PCI-DSS Level 1 compliance?"),
            ParsedQuestion(3, "Q3", "Audit", "Do you maintain a SOC 1 SSAE 18 Type II report?"),
            ParsedQuestion(4, "Q4", "Insurance", "What is your Cyber Liability Insurance coverage limit?"),
        ],
    )

    dummy_tok = "unit-test-" + "dummy"
    qnr = store.create_and_answer_questionnaire(
        pq,
        client_name="Adversarial Evaluator",
        use_claude=True,
        api_key=dummy_tok,
        transport=fake_claude_transport,
    )

    assert len(captured_requests) >= 1
    by_ref = {q["external_id"]: q for q in qnr["questions"]}

    # Q1 survives verbatim check
    assert by_ref["Q1"]["status"] == "answered"
    assert "[1]" in by_ref["Q1"]["answer_text"]
    assert by_ref["Q1"]["citations"][0]["chunk_id"] == enc_chunk["id"]

    # Q2, Q3, Q4 MUST ALL be forced to abstain despite mock Claude trying to bluff
    for bad in ("Q2", "Q3", "Q4"):
        assert by_ref[bad]["status"] == "abstained", f"{bad} leaked through verifier!"
        assert by_ref[bad]["answer_text"] == ABSTENTION_TEXT
        assert by_ref[bad]["citations"] == []

    # Credit burn tracked against $200 pool
    usage = store.get_usage_summary()
    assert usage["api_calls"] >= 1
    assert usage["cache_read_tokens"] >= 1100
    assert usage["month_spend_usd"] > 0.0
    assert usage["remaining_credit_usd"] < 200.0


def test_sme_resolution_and_reviewer_signoff(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")
    res = store.load_sample_packet(use_claude=False)
    qnr = res["questionnaire"]
    reg_q = next(q for q in qnr["questions"] if q["external_id"] == "REG-01")
    assert reg_q["status"] == "abstained"

    updated = store.update_question_review(
        reg_q["id"],
        answer_text="HarborVault does not currently process PHI or sign HIPAA BAAs.",
        sme_notes="Confirmed with General Counsel on 2026-12-11.",
        reviewer_approved=True,
        approved_by="Liam Patel (Legal)",
        resolve_abstention=True,
    )
    assert updated["sme_resolved_count"] == 1
    assert updated["abstained_count"] == 1
    u_q = next(q for q in updated["questions"] if q["id"] == reg_q["id"])
    assert u_q["status"] == "sme_resolved"
    assert u_q["reviewer_approved"] is True
