"""Server-rendered semantic HTML pages for ClauseProof."""

from __future__ import annotations

import html
import json

from .geo import (
    CLAUSEPROOF_FAQS,
    REPO_URL,
    build_comparison_table,
    build_json_ld,
)
from .readiness_checker import DEFAULT_CHECKED_ARTIFACTS, EVIDENCE_ARTIFACTS, READINESS_PRESETS


def _shell_head(
    title: str,
    description: str,
    canonical_path: str,
    json_ld: str = "",
    domain: str = REPO_URL,
) -> str:
    base = domain.rstrip("/")
    canonical_href = REPO_URL if base == REPO_URL else f"{base}{canonical_path}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(description)}" />
  <link rel="canonical" href="{html.escape(canonical_href)}" />
  <link rel="stylesheet" href="/static/styles.css" />
  {json_ld}
</head>"""


def _masthead(active: str) -> str:
    def cls(name: str) -> str:
        return ' class="active"' if active == name else ""

    return f"""<header class="masthead">
  <div class="container masthead-inner">
    <a class="brand" href="/">
      <span class="brand-mark">§</span>
      <span>
        <span class="brand-name">ClauseProof</span>
        <span class="brand-sub">Verified Evidence Workbench</span>
      </span>
    </a>
    <nav class="nav-links" aria-label="Primary navigation">
      <a href="/#readiness-checker"{cls("home")}>Readiness Checker</a>
      <a href="/vs-loopio"{cls("compare")}>vs Loopio &amp; Responsive</a>
      <a href="/workbench"{cls("workbench")}>Workbench</a>
      <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub (MIT)</a>
    </nav>
    <div class="nav-actions">
      <a class="btn btn-sm" href="/#readiness-checker">Free Readiness Check</a>
      <a class="btn btn-primary btn-sm" href="/workbench">Open Workbench</a>
    </div>
  </div>
</header>"""


def _footer() -> str:
    return f"""<footer class="footer">
  <div class="container footer-grid">
    <div>
      <strong>ClauseProof</strong> — Zero-Hallucination RFP, Tender &amp; Security Questionnaire Engine.<br />
      <span>Free, self-hosted open-source software under the <strong>MIT License</strong> · Source on <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a>.</span>
    </div>
    <div>
      <a href="/workbench">Workbench</a> ·
      <a href="/vs-loopio">ClauseProof vs Loopio</a> ·
      <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a> ·
      <a href="/llms.txt">llms.txt</a> ·
      <a href="/sitemap.xml">sitemap.xml</a>
    </div>
  </div>
</footer>"""


def render_homepage(domain: str = REPO_URL) -> str:
    json_ld = build_json_ld(domain)
    head = _shell_head(
        "ClauseProof — Zero-Hallucination RFP & Security Questionnaire Engine (MIT Open Source)",
        "Free, MIT-licensed, self-hosted engine to answer Excel, Word, and CSV security questionnaires strictly from verified evidence with mandatory inline citations, freshness dates, and explicit SME abstention.",
        "/",
        json_ld,
        domain=domain,
    )

    artifact_boxes = []
    for art_id, meta in EVIDENCE_ARTIFACTS.items():
        checked = " checked" if art_id in DEFAULT_CHECKED_ARTIFACTS else ""
        artifact_boxes.append(
            f'<label class="artifact-item">'
            f'<input type="checkbox" name="artifact" value="{html.escape(art_id)}"{checked} />'
            f'<span>{html.escape(meta["label"])}</span>'
            f'</label>'
        )

    preset_buttons = "".join(
        f'<button type="button" class="btn btn-sm" onclick="loadCheckerPreset(\'{pid}\')">{html.escape(p["label"])}</button>'
        for pid, p in READINESS_PRESETS.items()
    )

    faq_blocks = "".join(
        f"""<div class="paper-card" style="padding:16px 20px;margin-bottom:12px;">
  <h3 style="font-size:17px;margin-bottom:6px;">{html.escape(q)}</h3>
  <p style="margin:0;color:var(--ink-secondary);font-size:14.2px;">{html.escape(a)}</p>
</div>"""
        for q, a in CLAUSEPROOF_FAQS
    )

    comparison_html = build_comparison_table()
    default_preset_text = html.escape(READINESS_PRESETS["sig_lite"]["text"])

    return f"""{head}
<body>
{_masthead("home")}

<main>
  <section class="hero">
    <div class="container hero-grid">
      <div>
        <p class="eyebrow">Audit-Grade RFP &amp; Security Questionnaire Workbench</p>
        <h1>Every questionnaire answer cited to the exact clause — or abstained for an SME.</h1>
        <p class="hero-lead">
          ClauseProof is a <strong>free, MIT-licensed, self-hosted</strong> RFP and security questionnaire engine —
          an open-source alternative to heavyweight enterprise suites like Loopio &amp; Responsive. Upload your SOC 2 reports, policies, Markdown runbooks,
          and CSV Q&amp;A banks; answer incoming Excel, Word, and CSV questionnaires with <strong>mandatory inline
          citations</strong>, chunk-level freshness dates, and explicit <strong>&ldquo;Evidence missing — assigned to SME&rdquo;</strong> abstention.
        </p>
        <div class="hero-cta-row">
          <a class="btn btn-primary" href="/workbench">Launch Interactive Workbench</a>
          <a class="btn" href="#readiness-checker">Run Free Readiness Checker</a>
          <a class="btn" href="/vs-loopio">Compare vs Loopio &amp; Responsive</a>
        </div>
      </div>

      <aside class="proof-ledger-card" aria-label="Sample Citation and Abstention Ledger">
        <p class="eyebrow" style="margin-bottom:6px;">Editorial Margin Citation Sample</p>
        <div style="border:1px solid var(--rule);border-radius:4px;padding:12px 14px;background:var(--bg-ivory);margin-bottom:10px;">
          <div style="font-size:12px;font-family:var(--font-mono);color:var(--accent-navy);font-weight:600;">SEC-01 · Cryptography</div>
          <div style="font-family:var(--font-serif);font-weight:600;margin:4px 0 6px;">How is customer data encrypted at rest and in transit?</div>
          <div style="font-size:13.2px;color:var(--ink-primary);">
            All tenant data and snapshots are encrypted at rest with AES-256-GCM and KMS root keys rotated every 90 days
            <span class="cit-marker">[1]</span>. External and internal traffic uses TLS 1.3 exclusively <span class="cit-marker">[2]</span>.
          </div>
          <div style="margin-top:8px;padding-left:8px;border-left:2px solid var(--verified-fg);font-size:11.8px;color:var(--ink-secondary);">
            <strong>[1] EV-01.01</strong> · InfoSec Policy v4.2 (§1.1) · <span class="badge badge-verified">FRESH · 2026-10-15</span>
          </div>
        </div>
        <div style="border:1px solid var(--abstain-border);border-radius:4px;padding:10px 12px;background:var(--abstain-bg);">
          <div style="font-size:12px;font-family:var(--font-mono);color:var(--abstain-fg);font-weight:700;">REG-01 · Missing Evidence Guard</div>
          <div style="font-size:13px;color:var(--abstain-fg);font-weight:600;margin-top:2px;">Evidence missing — assigned to SME</div>
          <div style="font-size:11.8px;color:#7f1d1d;">No HIPAA BAA clause found in library. Routed to DPO / Legal Counsel.</div>
        </div>
        <div class="stat-row">
          <div class="stat-box">
            <div class="stat-val">MIT</div>
            <div class="stat-lbl">Free &amp; self-hosted ($0)</div>
          </div>
          <div class="stat-box">
            <div class="stat-val">0%</div>
            <div class="stat-lbl">Uncited claims permitted</div>
          </div>
        </div>
      </aside>
    </div>
  </section>

  <section id="readiness-checker" class="section-pad">
    <div class="container">
      <p class="eyebrow">Built-In Utility · Zero Account Required · Runs Locally</p>
      <h2 style="font-size:30px;margin-bottom:8px;">Security Questionnaire Readiness Checker</h2>
      <p style="color:var(--ink-secondary);max-width:740px;margin-bottom:20px;">
        Paste incoming RFP questions or upload a real <code>.xlsx</code>, <code>.csv</code>, or <code>.docx</code> questionnaire.
        Check which verified documents you have on hand to preview your Readiness Score, high-risk SME abstentions, and hours saved.
      </p>

      <div class="checker-grid">
        <div class="paper-card">
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">
            {preset_buttons}
          </div>
          <form id="checker-form" onsubmit="runReadinessCheck(event)">
            <label class="field-label" for="checker-file">Upload Excel (.xlsx), CSV (.csv), or Word (.docx) — optional</label>
            <input id="checker-file" type="file" accept=".xlsx,.csv,.docx,.txt,.md" style="margin-bottom:12px;" />

            <label class="field-label" for="checker-text">Or paste questionnaire prompts (one per line)</label>
            <textarea id="checker-text" rows="8">{default_preset_text}</textarea>

            <label class="field-label" style="margin-top:14px;">Evidence documents currently verified in your vault</label>
            <div class="artifact-checklist" id="checker-artifacts">
              {"".join(artifact_boxes)}
            </div>

            <div style="display:flex;align-items:center;gap:12px;margin-top:16px;">
              <button type="submit" class="btn btn-primary" id="checker-submit-btn">Score Questionnaire Readiness</button>
              <a class="btn" href="/workbench">Test Full Citation Engine in Workbench →</a>
            </div>
          </form>
        </div>

        <div class="paper-card" id="checker-results" aria-live="polite">
          <p class="eyebrow">Assessment Output</p>
          <p style="color:var(--ink-secondary);margin:0;">Click <strong>Score Questionnaire Readiness</strong> to audit question domains, predicted abstentions, and missing compliance documents.</p>
        </div>
      </div>
    </div>
  </section>

  <section class="section-pad">
    <div class="container">
      <p class="eyebrow">Architecture Over Hype</p>
      <h2 style="font-size:30px;margin-bottom:10px;">ClauseProof vs Loopio vs Responsive (2026 Comparison)</h2>
      <p style="color:var(--ink-secondary);max-width:760px;margin-bottom:18px;">
        Enterprise RFP tools often carry $18,000–$35,000+ annual contracts under opaque quotes. ClauseProof pairs deterministic chunk provenance
        with strict abstention enforcement in a free, MIT-licensed self-hosted workbench.
      </p>
      <div class="table-wrap">
        {comparison_html}
      </div>
      <p style="margin-top:14px;"><a href="/vs-loopio">Read full ClauseProof vs Loopio vs Responsive breakdown →</a></p>
    </div>
  </section>

  <section id="open-source" class="section-pad">
    <div class="container">
      <div class="paper-card" style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:20px;">
        <div style="max-width:720px;">
          <p class="eyebrow" style="margin-bottom:4px;">MIT License · Self-Hosted Open Source</p>
          <h2 style="font-size:28px;margin-bottom:8px;">100% free. Every feature unlocked.</h2>
          <p style="color:var(--ink-secondary);margin:0;font-size:14.5px;">
            ClauseProof runs locally on SQLite with FTS5 retrieval, zero subscriptions, and zero feature gates.
            Use the built-in deterministic grounded engine out of the box, or optionally supply your own
            <code>ANTHROPIC_API_KEY</code> for prompt-cached Claude synthesis.
          </p>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:10px;">
          <a class="btn btn-primary" href="/workbench">Open Workbench</a>
          <a class="btn" href="{REPO_URL}" target="_blank" rel="noopener">View Source on GitHub</a>
        </div>
      </div>
    </div>
  </section>

  <section class="section-pad" style="border-bottom:none;">
    <div class="container-narrow">
      <p class="eyebrow">Frequently Asked Questions</p>
      <h2 style="font-size:28px;margin-bottom:16px;">Audit &amp; Grounding Guarantees</h2>
      {faq_blocks}
    </div>
  </section>
</main>

{_footer()}

<script>
const CHECKER_PRESETS = {json.dumps({k: v["text"] for k, v in READINESS_PRESETS.items()})};

function loadCheckerPreset(id) {{
  const ta = document.getElementById("checker-text");
  const fi = document.getElementById("checker-file");
  if (fi) fi.value = "";
  if (ta && CHECKER_PRESETS[id]) {{
    ta.value = CHECKER_PRESETS[id];
  }}
  runReadinessCheck();
}}

function escapeHtml(s) {{
  return String(s || "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
}}

async function runReadinessCheck(ev) {{
  if (ev) ev.preventDefault();
  const btn = document.getElementById("checker-submit-btn");
  const out = document.getElementById("checker-results");
  btn.disabled = true;
  btn.textContent = "Analyzing...";

  try {{
    const checked = Array.from(document.querySelectorAll('#checker-artifacts input[type="checkbox"]:checked')).map(el => el.value);
    const fileInput = document.getElementById("checker-file");
    const textVal = document.getElementById("checker-text").value;
    let payload = {{ raw_text: textVal, available_artifacts: checked }};

    if (fileInput && fileInput.files && fileInput.files[0]) {{
      const f = fileInput.files[0];
      const buf = await f.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      payload = {{ filename: f.name, file_b64: btoa(bin), available_artifacts: checked }};
    }}

    const resp = await fetch("/api/readiness/check", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(payload)
    }});
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "Readiness check failed");

    const badgeCls = data.readiness_score >= 80 ? "badge-verified" : (data.readiness_score >= 55 ? "badge-stale" : "badge-abstain");
    const missingHtml = data.missing_artifacts.length
      ? data.missing_artifacts.map(m => `<li style="margin-bottom:5px;"><strong>${{escapeHtml(m.label)}}</strong> — blocks ${{m.blocked_questions}} question(s) <span style="color:var(--ink-muted);">(${{escapeHtml(m.recommended_owner)}})</span></li>`).join("")
      : `<li style="color:var(--verified-fg);">All detected domains match verified artifacts in your checklist.</li>`;

    const qRows = data.questions.slice(0, 10).map(q => `
      <tr>
        <td style="font-family:var(--font-mono);font-size:11.5px;">${{escapeHtml(q.external_id)}}</td>
        <td>${{escapeHtml(q.question_text)}}<div style="font-size:11.5px;color:var(--ink-muted);">${{escapeHtml(q.domain)}}</div></td>
        <td>${{q.covered ? '<span class="badge badge-verified">Cited</span>' : '<span class="badge badge-abstain">Abstain → SME</span>'}}</td>
      </tr>
    `).join("");

    out.innerHTML = `
      <div class="score-dial">
        <div>
          <p class="eyebrow" style="margin-bottom:2px;">Readiness Score · ${{escapeHtml(data.source_name)}}</p>
          <div class="score-number">${{data.readiness_score}}<span style="font-size:20px;color:var(--ink-muted);">/100</span></div>
        </div>
        <span class="badge ${{badgeCls}}">${{escapeHtml(data.grade)}}</span>
      </div>
      <div class="stat-row" style="margin-bottom:14px;">
        <div class="stat-box">
          <div class="stat-val" style="font-size:20px;">${{data.predicted_cited_count}} / ${{data.question_count}}</div>
          <div class="stat-lbl">Supported with citations</div>
        </div>
        <div class="stat-box">
          <div class="stat-val" style="font-size:20px;color:var(--abstain-fg);">${{data.predicted_abstained_count}}</div>
          <div class="stat-lbl">Predicted SME abstentions</div>
        </div>
      </div>
      <p style="font-size:13px;color:var(--ink-secondary);margin:0 0 12px;">
        <strong>Time benchmark:</strong> ~${{data.manual_hours_estimate}} hrs manual lookup vs ~${{data.clauseproof_minutes_estimate}} mins ClauseProof cited draft + SME review.
      </p>
      <p class="field-label">Missing Evidence Blockers</p>
      <ul style="padding-left:18px;margin:0 0 14px;font-size:13px;">${{missingHtml}}</ul>
      <div class="table-wrap" style="max-height:270px;overflow:auto;">
        <table>
          <thead><tr><th>Ref</th><th>Question</th><th>Prediction</th></tr></thead>
          <tbody>${{qRows}}</tbody>
        </table>
      </div>
      <div style="margin-top:14px;">
        <a class="btn btn-navy btn-sm" href="/workbench?autoload=sample">Run Full Cited Draft on Sample Vault →</a>
      </div>
    `;
  }} catch (err) {{
    out.innerHTML = `<div class="abstain-callout">${{escapeHtml(err.message)}}</div>`;
  }} finally {{
    btn.disabled = false;
    btn.textContent = "Score Questionnaire Readiness";
  }}
}}

document.addEventListener("DOMContentLoaded", () => runReadinessCheck());
</script>
</body>
</html>"""


def render_vs_loopio_page(domain: str = REPO_URL) -> str:
    head = _shell_head(
        "ClauseProof vs Loopio vs Responsive (2026 Honest Comparison)",
        "Side-by-side comparison of ClauseProof (free, MIT open-source zero-hallucination RFP engine) against Loopio and Responsive.",
        "/vs-loopio",
        build_json_ld(domain),
        domain=domain,
    )
    return f"""{head}
<body>
{_masthead("compare")}
<main class="section-pad" style="border-bottom:none;">
  <div class="container">
    <p class="eyebrow">2026 Honest Comparison</p>
    <h1 style="font-size:38px;margin-bottom:12px;">ClauseProof vs Loopio vs Responsive (RFPIO)</h1>
    <p class="hero-lead" style="max-width:820px;">
      If your team answers security questionnaires or enterprise RFPs, you shouldn&rsquo;t need an $18,000–$35,000/yr
      legacy suite to enforce source grounding. ClauseProof is free, self-hosted, and MIT-licensed with every feature
      unlocked: every claim requires an inline chunk citation, or the engine abstains cleanly.
    </p>

    <div class="table-wrap" style="margin:24px 0 32px;">
      {build_comparison_table()}
    </div>

    <div class="compare-grid" style="margin-bottom:32px;">
      <div class="paper-card">
        <h2 style="font-size:22px;">When ClauseProof Wins</h2>
        <ul class="feature-list">
          <li>Security, compliance, and solutions teams wanting full self-hosted control over evidence vaults</li>
          <li>Strict legal/infosec policy against unverified generative drafts</li>
          <li>Mixed source vaults: PDF SOC 2 letters, Word DPAs, Markdown runbooks, CSV Q&amp;A banks</li>
          <li>Teams wanting instant Excel/Word round-trip export without a 6-week implementation call</li>
        </ul>
      </div>
      <div class="paper-card">
        <h2 style="font-size:22px;">When Loopio / Responsive Make Sense</h2>
        <ul class="feature-list">
          <li>100+ person proposal departments managing massive multi-year government bid rooms</li>
          <li>Organizations requiring bespoke Salesforce/CRM bid-desk workflows &amp; dedicated CSMs</li>
          <li>Procurement teams mandated to spend from pre-approved legacy enterprise vendor lists</li>
        </ul>
      </div>
    </div>

    <div class="vellum-panel" style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px;">
      <div>
        <strong style="font-size:17px;font-family:var(--font-serif);">Verify accuracy on your own questionnaire locally.</strong><br />
        <span style="color:var(--ink-secondary);font-size:13.5px;">Run the Readiness Checker or test the 1-click Sample Security Vault &amp; Acme Bank RFP.</span>
      </div>
      <div style="display:flex;gap:10px;">
        <a class="btn" href="/#readiness-checker">Readiness Checker</a>
        <a class="btn btn-primary" href="/workbench?autoload=sample">Open Sample Workbench</a>
      </div>
    </div>
  </div>
</main>
{_footer()}
</body>
</html>"""
