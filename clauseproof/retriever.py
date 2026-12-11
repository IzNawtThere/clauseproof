"""Deterministic hybrid evidence retriever (SQLite FTS5 + weighted concept/phrase scoring)."""

from __future__ import annotations

import math
import re
from typing import Any

from .models import RetrievedCandidate, evaluate_freshness

MIN_CANDIDATE_SCORE = 0.14

_QUERY_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "describe", "detail",
    "did", "do", "does", "explain", "for", "from", "has", "have", "how", "if",
    "in", "into", "is", "it", "its", "may", "must", "of", "on", "or", "our",
    "please", "provide", "shall", "should", "specify", "state", "support",
    "that", "the", "their", "them", "there", "these", "this", "to", "use",
    "used", "using", "vendor", "was", "were", "what", "when", "where", "whether",
    "which", "who", "will", "with", "would", "you", "your", "company", "organization",
    "system", "platform", "service", "services", "solution", "product", "customer",
    "customers", "data",
}

_SYNONYM_GROUPS: list[tuple[str, ...]] = [
    ("aes-256", "aes256", "encryption", "encrypted", "encrypt", "kms", "cmek", "at-rest"),
    ("tls", "ssl", "https", "hsts", "in-transit", "transit"),
    ("sso", "saml", "oidc", "oauth", "single sign-on", "okta", "azure ad", "entra"),
    ("mfa", "2fa", "multi-factor", "multifactor", "totp", "webauthn", "fido2"),
    ("soc2", "soc 2", "ssae", "aicpa", "type ii"),
    ("iso27001", "iso 27001", "isms"),
    ("gdpr", "dpa", "scc", "subprocessor", "sub-processor", "privacy", "uk gdpr", "ccpa"),
    ("pentest", "penetration", "vulnerability", "owasp", "sast", "dast", "cve"),
    ("bcp", "disaster recovery", "business continuity", "rto", "rpo", "failover", "backup", "backups"),
    ("incident", "breach", "notification", "siem", "alerting", "response"),
    ("rbac", "least privilege", "access control", "provisioning", "offboarding", "scim"),
    ("sla", "uptime", "availability", "99.9", "99.95", "99.99"),
    ("retention", "deletion", "purge", "erasure", "disposal"),
    ("hipaa", "baa", "ephi", "phi", "hitech"),
    ("fedramp", "govcloud", "fips"),
    ("pci", "pci-dss", "cardholder"),
]

_SYNONYM_MAP: dict[str, set[str]] = {}
for group in _SYNONYM_GROUPS:
    group_set = set(group)
    for term in group:
        _SYNONYM_MAP[term] = group_set


def normalize_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", text.lower())


def extract_query_terms(question_text: str, section_name: str = "") -> tuple[list[str], set[str]]:
    """Return (primary_terms, expanded_terms) preserving multi-word compliance tokens."""
    combined = f"{section_name} {question_text}".lower()
    raw_tokens = normalize_tokens(combined)
    primary = [t for t in raw_tokens if len(t) >= 2 and t not in _QUERY_STOPWORDS]

    # Also detect bigrams like "soc 2", "iso 27001", "at rest", "in transit", "penetration test"
    words = re.findall(r"[a-z0-9-]+", combined)
    for i in range(len(words) - 1):
        bg = f"{words[i]} {words[i + 1]}"
        if bg in _SYNONYM_MAP or bg in {"soc 2", "soc 1", "iso 27001", "iso 42001", "at rest", "in transit", "air gapped"}:
            primary.append(bg)

    # Deduplicate keeping order
    seen: set[str] = set()
    unique_primary: list[str] = []
    for t in primary:
        if t not in seen:
            seen.add(t)
            unique_primary.append(t)

    expanded: set[str] = set(unique_primary)
    for term in unique_primary:
        if term in _SYNONYM_MAP:
            expanded.update(_SYNONYM_MAP[term])
    return unique_primary, expanded


def score_chunk(
    question_text: str,
    section_name: str,
    chunk_row: dict[str, Any],
    fts_rank_bonus: float = 0.0,
) -> tuple[float, list[str]]:
    primary_terms, expanded_terms = extract_query_terms(question_text, section_name)
    if not primary_terms:
        return 0.0, []

    content_low = str(chunk_row.get("content", "")).lower()
    section_low = str(chunk_row.get("section_path", "")).lower()
    title_low = str(chunk_row.get("document_title", "")).lower()
    keywords_low = str(chunk_row.get("keywords", "")).lower()
    full_haystack = f"{title_low} {section_low} {keywords_low} {content_low}"

    content_tokens = set(normalize_tokens(full_haystack))
    matched: list[str] = []
    primary_hits = 0.0
    expanded_hits = 0.0

    for term in primary_terms:
        if " " in term:
            if term in full_haystack:
                primary_hits += 1.4
                matched.append(term)
        elif term in content_tokens or (len(term) >= 4 and term in full_haystack):
            weight = 1.25 if term in section_low or term in title_low else 1.0
            primary_hits += weight
            matched.append(term)

    for term in expanded_terms:
        if term in primary_terms:
            continue
        if " " in term:
            if term in full_haystack:
                expanded_hits += 0.45
                matched.append(term)
        elif term in content_tokens:
            expanded_hits += 0.35
            matched.append(term)

    # Question phrase / bigram overlap in actual body text (not just title)
    q_words = [w for w in normalize_tokens(question_text) if w not in _QUERY_STOPWORDS]
    bigram_bonus = 0.0
    for i in range(len(q_words) - 1):
        pair = f"{q_words[i]} {q_words[i + 1]}"
        if pair in content_low:
            bigram_bonus += 0.15

    # Coverage ratio against primary question terms
    coverage = primary_hits / max(1.0, math.sqrt(len(primary_terms)) * 1.4)
    exp_component = min(0.30, expanded_hits * 0.12)
    raw_score = (0.58 * min(1.0, coverage)) + exp_component + min(0.20, bigram_bonus) + min(0.12, fts_rank_bonus)

    # Penalize if zero primary terms matched in body/section AND only weak synonym hit
    if primary_hits == 0 and expanded_hits < 0.7:
        raw_score *= 0.35

    final_score = round(min(1.0, raw_score), 4)
    dedup_matched = list(dict.fromkeys(matched))
    return final_score, dedup_matched


def retrieve_candidates(
    question_text: str,
    section_name: str,
    chunks: list[dict[str, Any]],
    *,
    fts_scores: dict[str, float] | None = None,
    top_k: int = 5,
) -> list[RetrievedCandidate]:
    """Score all active library chunks deterministically and return top_k candidates."""
    fts_map = fts_scores or {}
    scored: list[RetrievedCandidate] = []

    for row in chunks:
        cid = str(row["id"])
        score, matched = score_chunk(
            question_text,
            section_name,
            row,
            fts_rank_bonus=fts_map.get(cid, 0.0),
        )
        if score < MIN_CANDIDATE_SCORE:
            continue

        fresh_info = evaluate_freshness(
            str(row.get("verified_at", "")),
            int(row.get("review_cycle_days") or 180),
        )
        scored.append(
            RetrievedCandidate(
                chunk_id=cid,
                citation_code=str(row.get("citation_code", cid)),
                document_id=str(row["document_id"]),
                document_title=str(row.get("document_title", "Verified Document")),
                doc_category=str(row.get("doc_category", "security_policy")),
                owner_name=str(row.get("owner_name", "Compliance Team")),
                section_path=str(row.get("section_path", "General")),
                content=str(row["content"]),
                verified_at=fresh_info["verified_at"],
                review_cycle_days=fresh_info["review_cycle_days"],
                freshness_status=fresh_info["freshness_status"],
                score=score,
                matched_terms=matched,
            )
        )

    freshness_rank = {"fresh": 0, "expiring_soon": 1, "stale": 2}
    scored.sort(key=lambda c: (-c.score, freshness_rank.get(c.freshness_status, 2), c.citation_code))
    return scored[:top_k]
