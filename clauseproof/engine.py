"""Orchestrates retrieval, Claude/local grounded generation, and strict citation verification."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from .claude_responder import (
    DEFAULT_CLAUDE_MODEL,
    ClaudeUsageRecord,
    answer_batch_with_claude,
    synthesize_grounded_answer_local,
)
from .models import ABSTENTION_TEXT, ParsedQuestion, RetrievedCandidate, infer_sme_owner
from .retriever import retrieve_candidates
from .verifier import RawModelAnswer, VerifiedAnswerResult, find_missing_high_specificity_topics, verify_and_finalize_response

BATCH_SIZE = 6


def process_questions_against_library(
    questions: list[tuple[str, ParsedQuestion]],
    active_chunks: list[dict[str, Any]],
    *,
    fts_lookup_fn: Callable[[str], dict[str, float]] | None = None,
    use_claude: bool | None = None,
    api_key: str | None = None,
    model: str | None = None,
    transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[dict[str, VerifiedAnswerResult], dict[str, list[RetrievedCandidate]], list[ClaudeUsageRecord]]:
    """Retrieve evidence, generate grounded responses, and enforce strict verification per question."""
    key = (api_key or os.environ.get("ANTHROPIC_API_KEY", "")).strip()
    run_claude = (use_claude if use_claude is not None else bool(key)) and (bool(key) or transport is not None)

    candidates_by_qid: dict[str, list[RetrievedCandidate]] = {}
    results: dict[str, VerifiedAnswerResult] = {}
    claude_queue: list[tuple[str, ParsedQuestion, list[RetrievedCandidate]]] = []
    usage_records: list[ClaudeUsageRecord] = []

    for qid, q_obj in questions:
        fts_scores = fts_lookup_fn(q_obj.question_text) if fts_lookup_fn else {}
        cands = retrieve_candidates(
            q_obj.question_text,
            q_obj.section_name,
            active_chunks,
            fts_scores=fts_scores,
            top_k=5,
        )
        candidates_by_qid[qid] = cands

        # Pre-synthesis hard gate: zero candidates or missing mandatory high-specificity term
        if not cands:
            results[qid] = VerifiedAnswerResult(
                status="abstained",
                answer_text=ABSTENTION_TEXT,
                confidence="unsupported",
                citations=[],
                abstention_reason=f"{ABSTENTION_TEXT}: No relevant evidence chunks matched in Knowledge Library.",
                assigned_sme=infer_sme_owner(q_obj.question_text, q_obj.section_name),
            )
            continue

        missing_specs = find_missing_high_specificity_topics(
            q_obj.question_text, [c.content for c in cands]
        )
        if missing_specs:
            topic_label, sme_role = missing_specs[0]
            results[qid] = VerifiedAnswerResult(
                status="abstained",
                answer_text=ABSTENTION_TEXT,
                confidence="unsupported",
                citations=[],
                abstention_reason=f"{ABSTENTION_TEXT}: Library lacks verified evidence covering `{topic_label}`.",
                assigned_sme=sme_role,
            )
            continue

        if run_claude:
            claude_queue.append((qid, q_obj, cands))
        else:
            raw_local = synthesize_grounded_answer_local(qid, q_obj, cands)
            results[qid] = verify_and_finalize_response(
                q_obj.question_text,
                q_obj.section_name,
                raw_local,
                cands,
            )

    if run_claude and claude_queue:
        chosen_model = (model or DEFAULT_CLAUDE_MODEL).strip()
        for idx in range(0, len(claude_queue), BATCH_SIZE):
            batch = claude_queue[idx : idx + BATCH_SIZE]
            raw_map, usage = answer_batch_with_claude(
                batch,
                api_key=key or "test-key",
                model=chosen_model,
                transport=transport,
            )
            usage_records.append(usage)
            for qid, q_obj, cands in batch:
                raw_ans = raw_map.get(
                    qid,
                    RawModelAnswer(
                        question_id=qid,
                        decision="ABSTAIN",
                        answer_text=ABSTENTION_TEXT,
                        missing_topic="Model omitted structured answer for this item",
                        suggested_sme_role=infer_sme_owner(q_obj.question_text, q_obj.section_name),
                    ),
                )
                results[qid] = verify_and_finalize_response(
                    q_obj.question_text,
                    q_obj.section_name,
                    raw_ans,
                    cands,
                )

    return results, candidates_by_qid, usage_records
