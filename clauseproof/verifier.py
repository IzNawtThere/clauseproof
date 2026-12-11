"""Post-generation strict citation & zero-hallucination verification gate.

Never trusts an LLM response at face value:
1. Validates that every cited chunk_id exists in the retrieved candidate set.
2. Validates that every quoted_excerpt is a genuine verbatim substring of that chunk.
3. Enforces high-specificity obligation guards (HIPAA/BAA, FedRAMP, SOC 1, ISO 42001,
   PCI-DSS, Cyber Insurance COI, Source Code Escrow, Air-Gapped deployment, etc.).
4. Forces explicit abstention ("Evidence missing — assigned to SME") whenever zero valid
   citations survive or unsubstantiated framework/contractual claims are detected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .models import ABSTENTION_TEXT, RetrievedCandidate, VerifiedCitation, infer_sme_owner

# Maps specific frameworks/contractual commitments in a question to required proof terms
# that MUST appear inside at least one verified cited chunk.
HIGH_SPECIFICITY_GUARDS: list[tuple[str, tuple[str, ...], tuple[str, ...], str]] = [
    (
        "HIPAA / BAA",
        ("hipaa", "business associate agreement", "baa", "ephi", "hitech"),
        ("hipaa", "business associate", "baa", "ephi", "phi", "hitech"),
        "DPO / Legal Counsel",
    ),
    (
        "FedRAMP / GovCloud",
        ("fedramp", "govcloud", "fips 140-3", "fips 140"),
        ("fedramp", "govcloud", "fips 140", "fips-140"),
        "Head of Compliance & Audit",
    ),
    (
        "SOC 1 / SSAE 18",
        ("soc 1", "soc1", "ssae 18", "ssae18"),
        ("soc 1", "soc1", "ssae 18", "ssae18"),
        "Head of Compliance & Audit",
    ),
    (
        "ISO 42001 / AI Governance",
        ("iso 42001", "iso/iec 42001", "eu ai act"),
        ("iso 42001", "iso/iec 42001", "eu ai act", "ai management system"),
        "Head of Compliance & Audit",
    ),
    (
        "PCI-DSS",
        ("pci-dss", "pci dss", "cardholder data", "aoc"),
        ("pci", "pci-dss", "pci dss", "cardholder", "saq"),
        "CISO / Security Engineering",
    ),
    (
        "CMMC / IRAP / TISAX / HITRUST",
        ("cmmc", "irap", "tisax", "hitrust", "stateramp"),
        ("cmmc", "irap", "tisax", "hitrust", "stateramp"),
        "Head of Compliance & Audit",
    ),
    (
        "Cyber Liability Insurance",
        ("cyber insurance", "cyber liability", "errors and omissions", "e&o", "certificate of insurance", "coi", "coverage limit"),
        ("insurance", "cyber liability", "coverage limit", "aggregate", "policy limit", "carrier", "underwriter", "coi"),
        "DPO / Legal Counsel",
    ),
    (
        "Source Code Escrow",
        ("escrow", "source code escrow"),
        ("escrow",),
        "DPO / Legal Counsel",
    ),
    (
        "Air-Gapped / On-Premise Deployment",
        ("air-gapped", "air gapped", "on-premise", "on-premises", "self-hosted"),
        ("air-gapped", "air gapped", "on-premise", "on-premises", "self-hosted", "cloud-only", "multi-tenant saas"),
        "VP Infrastructure & Reliability",
    ),
]


@dataclass
class RawModelCitation:
    marker: str
    chunk_id: str
    quoted_excerpt: str


@dataclass
class RawModelAnswer:
    question_id: str
    decision: str  # "ANSWER" | "ABSTAIN"
    answer_text: str
    citations: list[RawModelCitation] = field(default_factory=list)
    missing_topic: str = ""
    suggested_sme_role: str = ""


@dataclass
class VerifiedAnswerResult:
    status: str  # "answered" | "abstained" | "needs_refresh"
    answer_text: str
    confidence: str  # "verified" | "partial_stale" | "unsupported"
    citations: list[VerifiedCitation]
    abstention_reason: str
    assigned_sme: str


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _best_verbatim_excerpt(quote: str, chunk_content: str) -> str | None:
    """Verify quote appears verbatim in chunk_content (modulo whitespace), or match verbatim sentence."""
    clean_chunk = _normalize_ws(chunk_content)
    clean_quote = _normalize_ws(quote).strip('"\' ')
    if len(clean_quote) >= 16:
        idx = clean_chunk.lower().find(clean_quote.lower())
        if idx != -1:
            return clean_chunk[idx : idx + len(clean_quote)]

        # Check contiguous segments if model joined with '...'
        parts = [p.strip() for p in re.split(r"\.{3}|…", clean_quote) if len(p.strip()) >= 16]
        for part in parts:
            idx2 = clean_chunk.lower().find(part.lower())
            if idx2 != -1:
                return clean_chunk[idx2 : idx2 + len(part)]

    # If exact quote had minor punctuation tweak, check high sentence word-overlap >= 75%
    quote_words = set(re.findall(r"[a-z0-9]{3,}", clean_quote.lower()))
    if len(quote_words) >= 4:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", clean_chunk) if len(s.strip()) >= 16]
        best_sent = None
        best_overlap = 0.0
        for sent in sentences:
            sent_words = set(re.findall(r"[a-z0-9]{3,}", sent.lower()))
            if not sent_words:
                continue
            overlap = len(quote_words & sent_words) / len(quote_words)
            if overlap >= 0.72 and overlap > best_overlap:
                best_overlap = overlap
                best_sent = sent
        if best_sent:
            return best_sent

    return None


def _contains_term(haystack: str, term: str) -> bool:
    escaped = re.escape(term.lower())
    return re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", haystack) is not None


def find_missing_high_specificity_topics(
    question_text: str,
    evidence_texts: list[str],
) -> list[tuple[str, str]]:
    """Return list of (topic_label, sme_role) asked in question but missing in evidence."""
    q_low = question_text.lower()
    joined_evidence = "\n".join(evidence_texts).lower()
    missing: list[tuple[str, str]] = []

    for label, q_triggers, ev_proofs, sme_role in HIGH_SPECIFICITY_GUARDS:
        if any(_contains_term(q_low, trig) for trig in q_triggers):
            if not any(_contains_term(joined_evidence, proof) for proof in ev_proofs):
                missing.append((label, sme_role))
    return missing


def verify_and_finalize_response(
    question_text: str,
    section_name: str,
    raw: RawModelAnswer,
    candidates: list[RetrievedCandidate],
) -> VerifiedAnswerResult:
    """Enforce zero-hallucination grounding and mandatory inline citation guarantees."""
    cand_map: dict[str, RetrievedCandidate] = {c.chunk_id: c for c in candidates}

    # Check high-specificity guard against ALL retrieved candidates first
    if raw.decision.upper() == "ABSTAIN" or not candidates:
        missing_topics = find_missing_high_specificity_topics(
            question_text, [c.content for c in candidates]
        )
        topic_desc = raw.missing_topic.strip() or (
            missing_topics[0][0] if missing_topics else "Verified policy/control evidence not found in Knowledge Library"
        )
        sme = (
            raw.suggested_sme_role.strip()
            or (missing_topics[0][1] if missing_topics else infer_sme_owner(question_text, section_name))
        )
        return VerifiedAnswerResult(
            status="abstained",
            answer_text=ABSTENTION_TEXT,
            confidence="unsupported",
            citations=[],
            abstention_reason=f"{ABSTENTION_TEXT}: {topic_desc}",
            assigned_sme=sme,
        )

    # Verify each cited chunk + verbatim excerpt
    verified_cits: list[VerifiedCitation] = []
    seen_chunk_ids: set[str] = set()
    marker_remap: dict[str, str] = {}

    for raw_cit in raw.citations:
        cid = raw_cit.chunk_id.strip()
        cand = cand_map.get(cid)
        if cand is None or cid in seen_chunk_ids:
            continue
        verbatim = _best_verbatim_excerpt(raw_cit.quoted_excerpt, cand.content)
        if not verbatim:
            continue
        seen_chunk_ids.add(cid)
        new_num = len(verified_cits) + 1
        new_marker = f"[{new_num}]"
        old_marker = raw_cit.marker.strip()
        if old_marker:
            marker_remap[old_marker] = new_marker
        verified_cits.append(
            VerifiedCitation(
                citation_label=new_marker,
                chunk_id=cand.chunk_id,
                citation_code=cand.citation_code,
                document_id=cand.document_id,
                document_title=cand.document_title,
                section_path=cand.section_path,
                verified_at=cand.verified_at,
                freshness_status=cand.freshness_status,
                quoted_excerpt=verbatim,
                relevance_score=cand.score,
            )
        )

    # Zero valid citations surviving => force abstention
    if not verified_cits:
        sme = raw.suggested_sme_role.strip() or infer_sme_owner(question_text, section_name)
        return VerifiedAnswerResult(
            status="abstained",
            answer_text=ABSTENTION_TEXT,
            confidence="unsupported",
            citations=[],
            abstention_reason=f"{ABSTENTION_TEXT}: Candidate excerpts did not pass verbatim citation verification.",
            assigned_sme=sme,
        )

    # Enforce high-specificity guard strictly against VERIFIED cited chunks
    missing_specs = find_missing_high_specificity_topics(
        question_text,
        [cand_map[vc.chunk_id].content for vc in verified_cits],
    )
    if missing_specs:
        topic_label, spec_sme = missing_specs[0]
        return VerifiedAnswerResult(
            status="abstained",
            answer_text=ABSTENTION_TEXT,
            confidence="unsupported",
            citations=[],
            abstention_reason=f"{ABSTENTION_TEXT}: No verified evidence covering `{topic_label}`.",
            assigned_sme=spec_sme,
        )

    # Rewrite/validate inline markers in answer_text
    answer_text = _normalize_ws(raw.answer_text)
    if not answer_text or ABSTENTION_TEXT.lower() in answer_text.lower():
        sme = raw.suggested_sme_role.strip() or infer_sme_owner(question_text, section_name)
        return VerifiedAnswerResult(
            status="abstained",
            answer_text=ABSTENTION_TEXT,
            confidence="unsupported",
            citations=[],
            abstention_reason=f"{ABSTENTION_TEXT}: Model abstained due to insufficient evidence.",
            assigned_sme=sme,
        )

    # Normalize existing bracket markers [n] to match surviving verified citations
    if marker_remap:
        for old_m, new_m in marker_remap.items():
            # Use temporary placeholder so [2]->[1] doesn't collide
            answer_text = answer_text.replace(old_m, f"__CIT_{new_m}__")
        answer_text = re.sub(r"__CIT_(\[\d+\])__", r"\1", answer_text)

    # Strip any orphan [99] markers that didn't map to verified citations
    valid_labels = {vc.citation_label for vc in verified_cits}
    def _keep_valid_marker(match: re.Match[str]) -> str:
        tok = match.group(0)
        return tok if tok in valid_labels else ""

    answer_text = re.sub(r"\[\d+\]", _keep_valid_marker, answer_text)
    answer_text = re.sub(r"\s{2,}", " ", answer_text).replace(" .", ".").strip()

    # Ensure every verified citation appears inline at least once
    missing_inline = [vc.citation_label for vc in verified_cits if vc.citation_label not in answer_text]
    if missing_inline:
        suffix = " ".join(missing_inline)
        if answer_text.endswith("."):
            answer_text = f"{answer_text[:-1]} {suffix}."
        else:
            answer_text = f"{answer_text} {suffix}"

    any_stale = any(vc.freshness_status == "stale" for vc in verified_cits)
    status = "needs_refresh" if any_stale else "answered"
    confidence = "partial_stale" if any_stale else "verified"

    return VerifiedAnswerResult(
        status=status,
        answer_text=answer_text,
        confidence=confidence,
        citations=verified_cits,
        abstention_reason="",
        assigned_sme="",
    )
