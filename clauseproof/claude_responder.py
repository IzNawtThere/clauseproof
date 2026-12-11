"""Anthropic Claude grounded questionnaire responder + deterministic local evidence fallback.

Uses Python stdlib HTTPS with Prompt Caching (`cache_control: ephemeral`) on the strict
zero-hallucination system prompt, and logs token burn against the $200/mo Claude Ultra pool.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .models import ABSTENTION_TEXT, ParsedQuestion, RetrievedCandidate, infer_sme_owner
from .retriever import extract_query_terms, normalize_tokens
from .verifier import RawModelAnswer, RawModelCitation, find_missing_high_specificity_topics

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_CLAUDE_MODEL = os.environ.get("CLAUSEPROOF_CLAUDE_MODEL", "claude-sonnet-4-5-20250929")

MODEL_RATES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-sonnet-4-5-20250929": {
        "input": 3.00,
        "output": 15.00,
        "cache_write": 3.75,
        "cache_read": 0.30,
    },
    "claude-haiku-4-5-20251001": {
        "input": 1.00,
        "output": 5.00,
        "cache_write": 1.25,
        "cache_read": 0.10,
    },
}

GROUNDED_SYSTEM_PROMPT = """You are ClauseProof's zero-hallucination RFP, Tender, and Security Questionnaire response engine.

STRICT RULES (NON-NEGOTIABLE):
1. Return ONLY a single valid JSON object matching the schema below. No markdown fences or prose outside JSON.
2. Answer EVERY question STRICTLY from the supplied retrieved EVIDENCE CHUNKS for that question.
3. NEVER use outside knowledge, industry assumptions, or extrapolate unsupported compliance claims.
   - Having SOC 2 Type II does NOT imply HIPAA BAA, FedRAMP, SOC 1, ISO 42001, or PCI-DSS.
   - If a question asks for a specific certification, SLA number, insurance limit, or commitment NOT explicitly stated in its evidence chunks, you MUST ABSTAIN.
4. Every supported answer MUST include inline bracket citations like [1], [2] in `answer_text` and matching entries in `citations` where `quoted_excerpt` is copied VERBATIM from that `chunk_id`.
5. When evidence is missing, partial on a core requirement, or absent, set:
   - `"decision": "ABSTAIN"`
   - `"answer_text": "Evidence missing — assigned to SME"`
   - `"citations": []`
   - `"missing_topic": "<short description of missing proof>"`
   - `"suggested_sme_role": "<e.g. CISO / Security Engineering | DPO / Legal Counsel | Head of Compliance & Audit | VP Infrastructure & Reliability>"`
6. Keep prose calm, factual, concise, and audit-ready (2-4 crisp sentences per answer). Never exaggerate.

OUTPUT JSON SCHEMA:
{
  "answers": [
    {
      "question_id": "string",
      "decision": "ANSWER | ABSTAIN",
      "answer_text": "string with inline [1], [2] markers OR exact abstention string",
      "citations": [
        {
          "marker": "[1]",
          "chunk_id": "chk_...",
          "quoted_excerpt": "exact verbatim substring copied from the chunk content"
        }
      ],
      "missing_topic": "string",
      "suggested_sme_role": "string"
    }
  ]
}"""


@dataclass
class ClaudeUsageRecord:
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    estimated_cost_usd: float
    mode: str  # "claude_api" | "local_grounded"

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "mode": self.mode,
        }


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_write_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> float:
    rates = MODEL_RATES_PER_MTOK.get(model, MODEL_RATES_PER_MTOK["claude-sonnet-4-5-20250929"])
    cost = (
        (input_tokens / 1_000_000) * rates["input"]
        + (output_tokens / 1_000_000) * rates["output"]
        + (cache_write_tokens / 1_000_000) * rates["cache_write"]
        + (cache_read_tokens / 1_000_000) * rates["cache_read"]
    )
    return round(cost, 6)


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _default_http_post(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Anthropic API error ({exc.code}): {err_detail}") from exc


def synthesize_grounded_answer_local(
    question_id: str,
    question: ParsedQuestion,
    candidates: list[RetrievedCandidate],
) -> RawModelAnswer:
    """Deterministic zero-hallucination evidence synthesizer when offline / API key unset."""
    if not candidates or candidates[0].score < 0.24:
        return RawModelAnswer(
            question_id=question_id,
            decision="ABSTAIN",
            answer_text=ABSTENTION_TEXT,
            citations=[],
            missing_topic="No verified chunk meets the minimum evidence threshold",
            suggested_sme_role=infer_sme_owner(question.question_text, question.section_name),
        )

    missing_specs = find_missing_high_specificity_topics(
        question.question_text, [c.content for c in candidates]
    )
    if missing_specs:
        label, sme = missing_specs[0]
        return RawModelAnswer(
            question_id=question_id,
            decision="ABSTAIN",
            answer_text=ABSTENTION_TEXT,
            citations=[],
            missing_topic=f"Missing verified proof for {label}",
            suggested_sme_role=sme,
        )

    primary_terms, expanded_terms = extract_query_terms(question.question_text, question.section_name)
    primary_set = set(primary_terms)

    # Check that at least one primary query concept appears inside top candidate's actual body
    top = candidates[0]
    top_body_tokens = set(normalize_tokens(top.content))
    direct_body_hits = [
        t for t in primary_terms
        if (t in top_body_tokens if " " not in t else t in top.content.lower())
    ]
    if not direct_body_hits and top.score < 0.40:
        return RawModelAnswer(
            question_id=question_id,
            decision="ABSTAIN",
            answer_text=ABSTENTION_TEXT,
            citations=[],
            missing_topic="Insufficient direct evidence in library body text",
            suggested_sme_role=infer_sme_owner(question.question_text, question.section_name),
        )

    selected_pieces: list[tuple[RetrievedCandidate, str, str]] = []
    used_chunk_ids: set[str] = set()
    top_score = candidates[0].score

    for idx_cand, cand in enumerate(candidates[:3]):
        if cand.score < 0.23 or cand.chunk_id in used_chunk_ids:
            continue
        if idx_cand > 0 and cand.score < max(0.36, top_score * 0.65):
            continue
        # Handle CSV Q&A banks cleanly
        qa_match = re.search(r"Verified Answer:\s*(.+?)(?:\nSource Reference:|\nSME Owner:|$)", cand.content, re.S)
        if qa_match:
            ans_excerpt = re.sub(r"\s+", " ", qa_match.group(1)).strip()
            if len(ans_excerpt) >= 18:
                selected_pieces.append((cand, ans_excerpt, ans_excerpt))
                used_chunk_ids.add(cand.chunk_id)
                if len(selected_pieces) >= 2:
                    break
                continue

        # Score individual sentences / table rows inside chunk
        raw_units = [
            re.sub(r"^[\-\*•]\s+", "", s).strip()
            for s in re.split(r"(?<=[.!?])\s+|\n+", cand.content)
            if len(s.strip()) >= 20
        ]
        scored_units: list[tuple[int, float, str]] = []
        for u_idx, unit in enumerate(raw_units):
            u_low = unit.lower()
            if (
                u_low.startswith("question:")
                or u_low.startswith("source reference:")
                or u_low.startswith("sme owner:")
                or u_low.startswith("resilience control; verified commitment")
                or unit.isupper()
                or re.match(r"^section\s+\d+[:.]", u_low)
            ):
                continue
            u_tokens = set(normalize_tokens(unit))
            p_hits = sum(1.0 for t in primary_set if (t in u_low if " " in t else t in u_tokens))
            e_hits = sum(0.4 for t in expanded_terms if t not in primary_set and (t in u_low if " " in t else t in u_tokens))
            total = p_hits + e_hits
            if total > 0:
                scored_units.append((u_idx, total, unit))

        if not scored_units and cand == candidates[0] and raw_units:
            # Skip table header row if present
            fallback_unit = raw_units[1] if (len(raw_units) > 1 and "|" in raw_units[0]) else raw_units[0]
            scored_units = [(0, 0.5, fallback_unit)]

        if scored_units:
            # Keep highest-scoring unit for verbatim quote, plus up to 2 additional matching units in original order
            top_by_score = sorted(scored_units, key=lambda item: (-item[1], item[0]))
            best_quote = top_by_score[0][2]
            chosen_indices = {item[0] for item in top_by_score[:3] if item[1] >= 0.4}
            if not chosen_indices:
                chosen_indices = {top_by_score[0][0]}
            # Also include all matching table rows if this is a structured table chunk
            if any(u.startswith("Resilience Control:") or ";" in u for _, _, u in scored_units):
                chosen_indices = {item[0] for item in scored_units[:4]}

            ordered_texts = [u for i, _, u in sorted(scored_units, key=lambda x: x[0]) if i in chosen_indices]
            combined_prose = " ".join(
                (t if t.endswith((".", "!", "?")) else f"{t}.") for t in ordered_texts
            )
            if len(combined_prose) > 520:
                combined_prose = best_quote

            # Ensure best_quote is a verbatim substring of cand.content
            if best_quote not in cand.content:
                for orig in re.split(r"(?<=[.!?])\s+|\n+", cand.content):
                    if best_quote in orig:
                        best_quote = orig.strip()
                        break

            selected_pieces.append((cand, combined_prose, best_quote))
            used_chunk_ids.add(cand.chunk_id)
            if len(selected_pieces) >= 2:
                break

    if not selected_pieces:
        return RawModelAnswer(
            question_id=question_id,
            decision="ABSTAIN",
            answer_text=ABSTENTION_TEXT,
            citations=[],
            missing_topic="No supporting clause could be extracted verbatim",
            suggested_sme_role=infer_sme_owner(question.question_text, question.section_name),
        )

    answer_sentences: list[str] = []
    citations: list[RawModelCitation] = []
    for idx, (cand, prose_text, quote_text) in enumerate(selected_pieces, start=1):
        marker = f"[{idx}]"
        clean_prose = prose_text.strip()
        if clean_prose.endswith("."):
            answer_sentences.append(f"{clean_prose[:-1]} {marker}.")
        elif clean_prose.endswith(("!", "?")):
            answer_sentences.append(f"{clean_prose} {marker}")
        else:
            answer_sentences.append(f"{clean_prose} {marker}.")
        citations.append(
            RawModelCitation(
                marker=marker,
                chunk_id=cand.chunk_id,
                quoted_excerpt=quote_text.strip(),
            )
        )

    return RawModelAnswer(
        question_id=question_id,
        decision="ANSWER",
        answer_text=" ".join(answer_sentences),
        citations=citations,
    )


def answer_batch_with_claude(
    items: list[tuple[str, ParsedQuestion, list[RetrievedCandidate]]],
    *,
    api_key: str | None = None,
    model: str | None = None,
    transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[dict[str, RawModelAnswer], ClaudeUsageRecord]:
    """Send a batch of questions + retrieved evidence chunks to Claude with prompt caching."""
    key = (api_key or os.environ.get("ANTHROPIC_API_KEY", "")).strip()
    chosen_model = (model or DEFAULT_CLAUDE_MODEL).strip()

    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Export ANTHROPIC_API_KEY to use live Claude synthesis, "
            "or run in local grounded evidence mode."
        )

    prompt_blocks: list[str] = []
    for q_id, q_obj, cands in items:
        prompt_blocks.append(
            f"### QUESTION_ID: {q_id} | Ref: {q_obj.external_id} | Section: {q_obj.section_name}\n"
            f"QUESTION: {q_obj.question_text}\n"
            "EVIDENCE CHUNKS:"
        )
        if not cands:
            prompt_blocks.append("  (NO CANDIDATE CHUNKS RETRIEVED — YOU MUST ABSTAIN)")
        else:
            for c in cands:
                prompt_blocks.append(
                    f'  - chunk_id="{c.chunk_id}" | source="{c.document_title}" '
                    f'| section="{c.section_path}" | verified_at="{c.verified_at}" '
                    f'| freshness="{c.freshness_status}"\n'
                    f'    TEXT: """{c.content}"""'
                )
        prompt_blocks.append("")

    user_text = (
        "Answer each question strictly using ONLY its listed EVIDENCE CHUNKS. "
        "Copy quoted_excerpt verbatim from the chunk TEXT, or ABSTAIN with exact text "
        f'"{ABSTENTION_TEXT}".\n\n' + "\n".join(prompt_blocks)
    )

    payload = {
        "model": chosen_model,
        "max_tokens": 4096,
        "temperature": 0,
        "system": [
            {
                "type": "text",
                "text": GROUNDED_SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [{"role": "user", "content": [{"type": "text", "text": user_text}]}],
    }

    headers = {
        "x-api-key": key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }

    post_fn = transport or _default_http_post
    body = post_fn(ANTHROPIC_API_URL, headers, payload)

    text_parts = [
        block.get("text", "")
        for block in body.get("content", [])
        if block.get("type") == "text"
    ]
    parsed_json = json.loads(_strip_json_fences("\n".join(text_parts)))

    answers_map: dict[str, RawModelAnswer] = {}
    for entry in parsed_json.get("answers", []):
        qid = str(entry.get("question_id", "")).strip()
        if not qid:
            continue
        raw_cits = [
            RawModelCitation(
                marker=str(c.get("marker", "")).strip(),
                chunk_id=str(c.get("chunk_id", "")).strip(),
                quoted_excerpt=str(c.get("quoted_excerpt", "")).strip(),
            )
            for c in entry.get("citations", [])
            if isinstance(c, dict)
        ]
        answers_map[qid] = RawModelAnswer(
            question_id=qid,
            decision=str(entry.get("decision", "ABSTAIN")).strip().upper(),
            answer_text=str(entry.get("answer_text", "")).strip(),
            citations=raw_cits,
            missing_topic=str(entry.get("missing_topic", "")).strip(),
            suggested_sme_role=str(entry.get("suggested_sme_role", "")).strip(),
        )

    usage_raw = body.get("usage", {})
    in_tok = int(usage_raw.get("input_tokens", 0))
    out_tok = int(usage_raw.get("output_tokens", 0))
    cache_w = int(usage_raw.get("cache_creation_input_tokens", 0))
    cache_r = int(usage_raw.get("cache_read_input_tokens", 0))

    usage = ClaudeUsageRecord(
        model=chosen_model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_creation_input_tokens=cache_w,
        cache_read_input_tokens=cache_r,
        estimated_cost_usd=estimate_cost_usd(chosen_model, in_tok, out_tok, cache_w, cache_r),
        mode="claude_api",
    )
    return answers_map, usage
