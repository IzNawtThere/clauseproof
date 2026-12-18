"""Core domain models, freshness math, and zero-hallucination abstention constants."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
import re
from typing import Any

ABSTENTION_TEXT = "Evidence missing — assigned to SME"
DEFAULT_REVIEW_CYCLE_DAYS = 180
EXPIRING_SOON_WINDOW_DAYS = 30
CLAUDE_ULTRA_MONTHLY_CREDIT_USD = 200.0

SME_ROUTING_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (
        ("hipaa", "baa", "phi", "gdpr", "dpa", "privacy", "subprocessor", "ccpa", "scc", "retention", "deletion", "legal", "indemnity", "liability", "escrow"),
        "DPO / Legal Counsel",
    ),
    (
        ("fedramp", "govcloud", "iso", "soc 2", "soc2", "soc 1", "audit", "penetration", "pentest", "vulnerability", "cmmc", "pci", "irap", "compliance", "insurance", "coi"),
        "Head of Compliance & Audit",
    ),
    (
        ("encrypt", "aes", "kms", "tls", "sso", "saml", "oidc", "mfa", "rbac", "iam", "key", "password", "logging", "siem", "firewall", "zero trust"),
        "CISO / Security Engineering",
    ),
    (
        ("sla", "uptime", "rto", "rpo", "backup", "disaster", "bcp", "failover", "region", "residency", "kubernetes", "on-premise", "air-gapped", "architecture"),
        "VP Infrastructure & Reliability",
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def parse_iso_date(value: str | None, fallback: str | None = None) -> date:
    raw = (value or "").strip()
    if raw:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y"):
            try:
                return datetime.strptime(raw[:10], fmt).date()
            except ValueError:
                continue
    if fallback:
        return datetime.strptime(fallback[:10], "%Y-%m-%d").date()
    return datetime.now(timezone.utc).date()


def evaluate_freshness(
    verified_at: str,
    review_cycle_days: int = DEFAULT_REVIEW_CYCLE_DAYS,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Compute deterministic freshness status and days since verification."""
    ref = reference_date or datetime.now(timezone.utc).date()
    ver_date = parse_iso_date(verified_at, fallback=ref.isoformat())
    cycle = max(1, int(review_cycle_days or DEFAULT_REVIEW_CYCLE_DAYS))
    age_days = (ref - ver_date).days
    days_remaining = cycle - age_days
    if age_days > cycle:
        status = "stale"
    elif days_remaining <= EXPIRING_SOON_WINDOW_DAYS:
        status = "expiring_soon"
    else:
        status = "fresh"
    return {
        "verified_at": ver_date.isoformat(),
        "review_cycle_days": cycle,
        "age_days": age_days,
        "days_remaining": days_remaining,
        "freshness_status": status,
    }


def infer_sme_owner(question_text: str, section_name: str = "") -> str:
    """Deterministically route an unanswered question to the appropriate SME role."""
    haystack = f"{section_name} {question_text}".lower()
    for keywords, role in SME_ROUTING_KEYWORDS:
        for kw in keywords:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", haystack):
                return role
    return "Security & Compliance Lead"


@dataclass
class ParsedChunk:
    chunk_index: int
    section_path: str
    content: str
    page_number: int | None = None
    row_number: int | None = None
    verified_at: str | None = None
    keywords: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParsedQuestion:
    seq_index: int
    external_id: str
    section_name: str
    question_text: str
    expected_format: str = "free_text"
    sheet_name: str = ""
    row_index: int | None = None
    answer_col_index: int | None = None
    table_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RetrievedCandidate:
    chunk_id: str
    citation_code: str
    document_id: str
    document_title: str
    doc_category: str
    owner_name: str
    section_path: str
    content: str
    verified_at: str
    review_cycle_days: int
    freshness_status: str
    score: float
    matched_terms: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerifiedCitation:
    citation_label: str
    chunk_id: str
    citation_code: str
    document_id: str
    document_title: str
    section_path: str
    verified_at: str
    freshness_status: str
    quoted_excerpt: str
    relevance_score: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
