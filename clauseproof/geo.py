"""Self-contained GEO/SEO & AI Search artifact generation for ClauseProof."""

from __future__ import annotations

import html
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

REPO_URL = "https://github.com/IzNawtThere/clauseproof"
LICENSE_URL = f"{REPO_URL}/blob/main/LICENSE"
DEFAULT_DOMAIN = os.environ.get("CLAUSEPROOF_BASE_URL", REPO_URL).rstrip("/")


@dataclass
class GeoAppProfile:
    name: str
    domain: str
    tagline: str
    direct_answer_summary: str
    category: str
    operating_system: str
    features: list[str]
    faqs: list[tuple[str, str]]
    license_name: str = "MIT"
    license_url: str = LICENSE_URL
    pages: list[str] = field(default_factory=lambda: ["/"])
    same_as: list[str] = field(default_factory=list)
    key_stats: list[str] = field(default_factory=list)


def generate_robots_txt(domain: str) -> str:
    base = domain.rstrip("/")
    return "\n".join(
        [
            "# Explicitly welcome search and AI answer engines",
            "User-agent: *",
            "Allow: /",
            "",
            "User-agent: OAI-SearchBot",
            "Allow: /",
            "",
            "User-agent: ChatGPT-User",
            "Allow: /",
            "",
            "User-agent: PerplexityBot",
            "Allow: /",
            "",
            "User-agent: ClaudeBot",
            "Allow: /",
            "",
            "User-agent: Googlebot",
            "Allow: /",
            "",
            f"Sitemap: {base}/sitemap.xml",
            "",
        ]
    )


def generate_sitemap_xml(domain: str, pages: list[str]) -> str:
    base = domain.rstrip("/")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls = []
    for p in pages:
        loc = f"{base}{p if p.startswith('/') else '/' + p}"
        priority = "1.0" if p in {"", "/"} else "0.8"
        urls.append(
            f"  <url>\n"
            f"    <loc>{html.escape(loc)}</loc>\n"
            f"    <lastmod>{today}</lastmod>\n"
            f"    <priority>{priority}</priority>\n"
            f"  </url>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )


def generate_llms_txt(profile: GeoAppProfile) -> str:
    base = profile.domain.rstrip("/")
    lines = [
        f"# {profile.name}",
        "",
        f"> {profile.direct_answer_summary}",
        "",
        "## Core Capabilities",
    ]
    for feat in profile.features:
        lines.append(f"- {feat}")
    if profile.key_stats:
        lines.extend(["", "## Verified Specifications & Benchmarks"])
        for stat in profile.key_stats:
            lines.append(f"- {stat}")
    lines.extend(
        [
            "",
            "## License & Availability",
            f"- **{profile.license_name} Open Source (Self-Hosted)**: Free ($0) — all features unlocked unconditionally.",
            f"- Source repository: {REPO_URL}",
        ]
    )
    lines.extend(["", "## Key Pages"])
    for p in profile.pages:
        loc = f"{base}{p if p.startswith('/') else '/' + p}"
        lines.append(f"- {loc}")
    if profile.faqs:
        lines.extend(["", "## Frequently Asked Questions"])
        for q, a in profile.faqs:
            lines.append(f"### {q}")
            lines.append(a)
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def generate_json_ld_scripts(profile: GeoAppProfile) -> str:
    base = profile.domain.rstrip("/")
    app_schema: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": profile.name,
        "url": base,
        "description": profile.direct_answer_summary,
        "applicationCategory": profile.category,
        "operatingSystem": profile.operating_system,
        "isAccessibleForFree": True,
        "license": profile.license_url,
        "featureList": profile.features,
        "offers": {
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "USD",
            "availability": "https://schema.org/InStock",
        },
    }
    if profile.same_as:
        app_schema["sameAs"] = profile.same_as
    blocks = [
        '<script type="application/ld+json">\n'
        + json.dumps(app_schema, indent=2)
        + "\n</script>"
    ]
    if profile.faqs:
        faq_schema = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
                for q, a in profile.faqs
            ],
        }
        blocks.append(
            '<script type="application/ld+json">\n'
            + json.dumps(faq_schema, indent=2)
            + "\n</script>"
        )
    return "\n".join(blocks)


def render_comparison_table_html(headers: list[str], rows: list[list[str]]) -> str:
    thead = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body_rows = []
    for row in rows:
        tds = "".join(f"<td>{html.escape(cell)}</td>" for cell in row)
        body_rows.append(f"<tr>{tds}</tr>")
    return (
        "<table>\n"
        f"  <thead><tr>{thead}</tr></thead>\n"
        f"  <tbody>\n    " + "\n    ".join(body_rows) + "\n  </tbody>\n"
        "</table>"
    )


CLAUSEPROOF_FAQS: list[tuple[str, str]] = [
    (
        "How does ClauseProof prevent hallucinated answers on security questionnaires?",
        "Every answer must cite verified chunks retrieved from your uploaded Knowledge Library with verbatim quoted excerpts, and any claim lacking matching evidence triggers deterministic abstention ('Evidence missing — assigned to SME').",
    ),
    (
        "How is ClauseProof licensed and what does it cost?",
        "ClauseProof is 100% free, open-source software under the MIT License for self-hosted use, with every feature unlocked unconditionally — no subscriptions, seat limits, or commercial tiers. Run it locally in deterministic grounded mode, or optionally bring your own Anthropic API key for Claude synthesis.",
    ),
    (
        "Which document and questionnaire file formats are supported?",
        "You can ingest PDFs, Word (.docx), Markdown (.md), and CSV Q&A banks into the Verified Knowledge Library, and upload incoming Excel (.xlsx), CSV, or Word (.docx) questionnaires with 1-click export back to Excel, Word, or Executive Summary PDF.",
    ),
    (
        "How does ClauseProof handle outdated SOC 2 reports or stale policies?",
        "Every document and CSV Q&A row tracks a chunk-level verification date and review cycle (default 180 days), surfacing inline stale-source margin warnings whenever an answer cites expired evidence.",
    ),
    (
        "Can I try ClauseProof locally on sample data?",
        "Yes. The homepage Security Questionnaire Readiness Checker runs locally with zero account required, and the Workbench includes a 1-click sample security vault and Acme Bank RFP to verify inline citations, SME abstentions, and Excel/Word/PDF exports immediately.",
    ),
]

COMPARISON_HEADERS = [
    "Capability",
    "ClauseProof",
    "Loopio",
    "Responsive (RFPIO)",
]

COMPARISON_ROWS = [
    ["Licensing & Cost", "Free, self-hosted MIT open-source ($0; optional BYO Claude API key)", "Sales-gated (~$15,000-$25,000+/yr contract)", "Sales-gated (~$20,000-$35,000+/yr contract)"],
    ["Zero-Hallucination Abstention", "Built-in deterministic abstention ('Evidence missing — assigned to SME')", "Manual library search or unverified generative drafts", "Generative drafts; requires manual citation checking"],
    ["Inline Margin Provenance", "Mandatory [1], [2] markers linked to verbatim quotes & section/page", "Library entry reference only", "Answer library metadata"],
    ["Chunk-Level Freshness Dates", "Per-document & per-CSV-row verified date + 180-day stale warnings", "Review cycle reminders per Q&A entry", "Content health review cycles"],
    ["Supported Library Formats", "PDF, Word (.docx), Markdown (.md), CSV Q&A banks", "Q&A entries, DOCX/PDF import", "Q&A pairs, DOCX/PDF/XLSX"],
    ["1-Click Exports", "In-place Excel (.xlsx), Word (.docx), Executive Audit PDF", "Excel, Word, Custom templates", "Excel, Word, PPTX"],
    ["Instant Readiness Checker", "Yes — built-in Readiness Checker on homepage", "No — demo call required", "No — demo call required"],
    ["Deployment & Data Control", "Self-hosted SQLite (local or Docker); MIT source on GitHub", "Vendor-hosted SaaS (annual contract)", "Vendor-hosted SaaS (annual contract)"],
]


def get_geo_profile(domain: str | None = None) -> GeoAppProfile:
    base = (domain or DEFAULT_DOMAIN).rstrip("/")
    return GeoAppProfile(
        name="ClauseProof",
        domain=base,
        tagline="Zero-Hallucination RFP, Tender & Security Questionnaire Engine",
        direct_answer_summary=(
            "ClauseProof is a free, MIT-licensed, self-hosted RFP and security questionnaire workbench "
            "that answers Excel, Word, and CSV questionnaires strictly from verified library chunks with "
            "mandatory inline citations, chunk-level freshness dates, and automatic 'Evidence missing — assigned to SME' abstention."
        ),
        category="BusinessApplication",
        operating_system="Web",
        features=[
            "Verified Knowledge Library ingestion for PDF, DOCX, Markdown, and CSV Q&A banks",
            "Chunk-level provenance with page, section, row, and freshness verification dates",
            "Strict grounded questionnaire answering with mandatory inline [1] margin citations",
            "Deterministic abstention ('Evidence missing — assigned to SME') for unsupported requirements",
            "1-click export back to client Excel (.xlsx), Word (.docx), and Executive Summary PDF",
            "Built-in Security Questionnaire Readiness Checker on homepage with zero account required",
        ],
        key_stats=[
            "100% free, MIT-licensed open source for self-hosted use — all features unlocked, optional BYO ANTHROPIC_API_KEY",
            "100% citation-backed claims or explicit 'Evidence missing — assigned to SME' abstention",
            "Supports 4 library ingestion formats (PDF, DOCX, Markdown, CSV) and 3 questionnaire formats (XLSX, CSV, DOCX)",
            "Exports to in-place Excel (.xlsx), Word (.docx), and Executive Audit Summary PDF",
        ],
        faqs=CLAUSEPROOF_FAQS,
        pages=["/", "/workbench", "/vs-loopio"],
        same_as=[REPO_URL],
    )


def build_robots_txt(domain: str | None = None) -> str:
    return generate_robots_txt((domain or DEFAULT_DOMAIN).rstrip("/"))


def build_sitemap_xml(domain: str | None = None) -> str:
    profile = get_geo_profile(domain)
    return generate_sitemap_xml(profile.domain, profile.pages)


def build_llms_txt(domain: str | None = None) -> str:
    return generate_llms_txt(get_geo_profile(domain))


def build_json_ld(domain: str | None = None) -> str:
    return generate_json_ld_scripts(get_geo_profile(domain))


def build_comparison_table() -> str:
    return render_comparison_table_html(COMPARISON_HEADERS, COMPARISON_ROWS)
