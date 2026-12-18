"""Tests for Free Readiness Checker, GEO/SEO artifacts via geo_kit.py, and anti-AI-slop craft."""

from __future__ import annotations

from clauseproof.geo import REPO_URL, build_json_ld, build_llms_txt, build_robots_txt, build_sitemap_xml
from clauseproof.readiness_checker import analyze_questionnaire_readiness
from clauseproof.sample_data import build_sample_questionnaire_xlsx_bytes
from clauseproof.server import dispatch_request
from clauseproof.storage import ClauseProofStore


def test_readiness_checker_scores_pasted_and_xlsx():
    res_sig = analyze_questionnaire_readiness(preset_id="sig_lite")
    assert res_sig["question_count"] == 10
    assert 0 <= res_sig["readiness_score"] <= 100
    assert res_sig["predicted_abstained_count"] >= 2
    assert res_sig["manual_hours_estimate"] > 0
    assert len(res_sig["missing_artifacts"]) >= 2

    xlsx_bytes = build_sample_questionnaire_xlsx_bytes()
    res_xlsx = analyze_questionnaire_readiness(
        filename="Acme_RFP.xlsx",
        raw_bytes=xlsx_bytes,
        available_artifacts=["encryption_policy", "iam_sso_policy", "soc2_type2", "pentest_report", "dpa_gdpr", "bcp_dr_plan", "incident_response"],
    )
    assert res_xlsx["question_count"] == 10
    assert res_xlsx["predicted_abstained_count"] == 2
    assert res_xlsx["readiness_score"] == 80
    assert res_xlsx["grade"] == "Audit-Ready"


def test_geo_kit_artifacts_and_ssr_crawlability(tmp_path):
    store = ClauseProofStore(tmp_path / "cp.sqlite3")

    robots = build_robots_txt(REPO_URL)
    for bot in ("OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "ClaudeBot", "Googlebot"):
        assert bot in robots

    sitemap = build_sitemap_xml(REPO_URL)
    assert f"{REPO_URL}/vs-loopio" in sitemap
    assert f"{REPO_URL}/workbench" in sitemap
    assert "/pricing" not in sitemap
    assert "/billing" not in sitemap

    llms = build_llms_txt(REPO_URL)
    assert "MIT" in llms
    assert "Evidence missing" in llms

    json_ld = build_json_ld(REPO_URL)
    assert '"@type": "SoftwareApplication"' in json_ld
    assert '"@type": "FAQPage"' in json_ld
    assert '"isAccessibleForFree": true' in json_ld

    # Verify SSR homepage & /vs-loopio over HTTP dispatch
    st, _, body = dispatch_request("GET", "/", b"", store)
    assert st == 200
    html = body.decode("utf-8")
    assert "Security Questionnaire Readiness Checker" in html
    assert '"@type": "SoftwareApplication"' in html
    assert f'<link rel="canonical" href="{REPO_URL}" />' in html
    assert "<table>" in html
    assert "Loopio" in html
    assert "✨" not in html  # Anti-AI-slop check

    st2, _, body2 = dispatch_request("GET", "/vs-loopio", b"", store)
    assert st2 == 200
    assert "ClauseProof vs Loopio vs Responsive" in body2.decode("utf-8")

    st_wb, _, body_wb = dispatch_request("GET", "/workbench", b"", store)
    assert st_wb == 200
    assert "✨" not in body_wb.decode("utf-8")
