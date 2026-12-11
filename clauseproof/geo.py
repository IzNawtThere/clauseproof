"""GEO/SEO & AI Search artifact integration using studio/templates/geo_kit.py.

Loads the canonical studio template directly when available on disk, with a
self-contained runtime fallback so standalone Docker / Fly.io deploys stay identical.
"""

from __future__ import annotations

import html
import importlib.util
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STUDIO_GEO_KIT_PATH = Path(__file__).resolve().parent.parent.parent / "studio" / "templates" / "geo_kit.py"
DEFAULT_DOMAIN = os.environ.get("CLAUSEPROOF_BASE_URL", "https://clauseproof.com").rstrip("/")


def _load_studio_geo_kit():
    if STUDIO_GEO_KIT_PATH.is_file():
        spec = importlib.util.spec_from_file_location("studio_geo_kit", str(STUDIO_GEO_KIT_PATH))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            return mod
    return None


_STUDIO_KIT = _load_studio_geo_kit()

if _STUDIO_KIT is not None:
    GeoAppProfile = _STUDIO_KIT.GeoAppProfile
    generate_robots_txt = _STUDIO_KIT.generate_robots_txt
    generate_sitemap_xml = _STUDIO_KIT.generate_sitemap_xml
    generate_llms_txt = _STUDIO_KIT.generate_llms_txt
    generate_json_ld_scripts = _STUDIO_KIT.generate_json_ld_scripts
    render_comparison_table_html = _STUDIO_KIT.render_comparison_table_html
else:
    @dataclass
    class GeoAppProfile:  # type: ignore[no-redef]
        name: str
        domain: str
        tagline: str
        direct_answer_summary: str
        category: str
        operating_system: str
        pricing_tiers: list[dict[str, Any]]
        features: list[str]
        faqs: list[tuple[str, str]]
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
        lines.extend(["", "## Pricing"])
        for tier in profile.pricing_tiers:
            ccy = tier.get("currency", "USD")
            billing = tier.get("billing", "/month")
            lines.append(f"- **{tier['name']}**: {ccy} {tier['price']}{billing}")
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
        offers = [
            {
                "@type": "Offer",
                "name": t["name"],
                "price": str(t["price"]),
                "priceCurrency": t.get("currency", "USD"),
                "availability": "https://schema.org/InStock",
            }
            for t in profile.pricing_tiers
        ]
        app_schema: dict[str, Any] = {
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": profile.name,
            "url": base,
            "description": profile.direct_answer_summary,
            "applicationCategory": profile.category,
            "operatingSystem": profile.operating_system,
            "featureList": profile.features,
            "offers": offers,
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
        "How much does ClauseProof cost compared to Loopio or Responsive?",
        "ClauseProof offers transparent self-serve monthly plans at $99/month (Starter), $299/month (Growth), and $599/month (Scale) via Paddle Merchant of Record with 2-click self-serve cancellation, compared to $18,000-$30,000+ annual enterprise contracts typical of Loopio and Responsive.",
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
        "Can I test ClauseProof before creating an account or entering a card?",
        "Yes. The homepage Security Questionnaire Readiness Checker runs free with zero signup, and the Workbench includes a 1-click sample security vault and Acme Bank RFP to verify inline citations, SME abstentions, and Excel/Word/PDF exports immediately.",
    ),
]

COMPARISON_HEADERS = [
    "Capability",
    "ClauseProof",
    "Loopio",
    "Responsive (RFPIO)",
]

COMPARISON_ROWS = [
    ["Transparent Self-Serve Pricing", "$99 / $299 / $599 per month (no annual lock-in)", "Sales-gated (~$15,000-$25,000+/yr contract)", "Sales-gated (~$20,000-$35,000+/yr contract)"],
    ["Zero-Hallucination Abstention", "Built-in deterministic abstention ('Evidence missing — assigned to SME')", "Manual library search or unverified generative drafts", "Generative drafts; requires manual citation checking"],
    ["Inline Margin Provenance", "Mandatory [1], [2] markers linked to verbatim quotes & section/page", "Library entry reference only", "Answer library metadata"],
    ["Chunk-Level Freshness Dates", "Per-document & per-CSV-row verified date + 180-day stale warnings", "Review cycle reminders per Q&A entry", "Content health review cycles"],
    ["Supported Library Formats", "PDF, Word (.docx), Markdown (.md), CSV Q&A banks", "Q&A entries, DOCX/PDF import", "Q&A pairs, DOCX/PDF/XLSX"],
    ["1-Click Exports", "In-place Excel (.xlsx), Word (.docx), Executive Audit PDF", "Excel, Word, Custom templates", "Excel, Word, PPTX"],
    ["Free Pre-Signup Readiness Tool", "Yes — instant Readiness Checker on homepage", "No — demo call required", "No — demo call required"],
    ["Billing & Cancellation", "Paddle MoR, CLAUSEPROOF.COM descriptor, 2-click cancel", "Annual enterprise contract", "Annual enterprise contract"],
]


def get_geo_profile(domain: str | None = None) -> GeoAppProfile:
    base = (domain or DEFAULT_DOMAIN).rstrip("/")
    return GeoAppProfile(
        name="ClauseProof",
        domain=base,
        tagline="Zero-Hallucination RFP, Tender & Security Questionnaire Engine",
        direct_answer_summary=(
            "ClauseProof is a self-serve ($99/$299/$599/month) RFP and security questionnaire workbench "
            "that answers Excel, Word, and CSV questionnaires strictly from verified library chunks with "
            "mandatory inline citations, chunk-level freshness dates, and automatic 'Evidence missing — assigned to SME' abstention."
        ),
        category="BusinessApplication",
        operating_system="Web",
        pricing_tiers=[
            {"name": "Starter", "price": "99", "currency": "USD", "billing": "/month"},
            {"name": "Growth", "price": "299", "currency": "USD", "billing": "/month"},
            {"name": "Scale", "price": "599", "currency": "USD", "billing": "/month"},
        ],
        features=[
            "Verified Knowledge Library ingestion for PDF, DOCX, Markdown, and CSV Q&A banks",
            "Chunk-level provenance with page, section, row, and freshness verification dates",
            "Strict grounded questionnaire answering with mandatory inline [1] margin citations",
            "Deterministic abstention ('Evidence missing — assigned to SME') for unsupported requirements",
            "1-click export back to client Excel (.xlsx), Word (.docx), and Executive Summary PDF",
            "Free Security Questionnaire Readiness Checker on homepage with zero signup",
        ],
        key_stats=[
            "Self-serve pricing: $99/mo Starter, $299/mo Growth, $599/mo Scale (vs $20,000+/yr enterprise incumbents)",
            "100% citation-backed claims or explicit 'Evidence missing — assigned to SME' abstention",
            "Supports 4 library ingestion formats (PDF, DOCX, Markdown, CSV) and 3 questionnaire formats (XLSX, CSV, DOCX)",
            "Exports to in-place Excel (.xlsx), Word (.docx), and Executive Audit Summary PDF",
        ],
        faqs=CLAUSEPROOF_FAQS,
        pages=["/", "/workbench", "/vs-loopio", "/pricing", "/billing"],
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
