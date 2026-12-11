/* ClauseProof Interactive Legal/Editorial Workbench Frontend */

const state = {
  documents: [],
  questionnaires: [],
  activeQuestionnaire: null,
  activeFilter: "all",
  health: null,
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[c]));
}

function showToast(message, tone = "info") {
  const el = document.getElementById("global-toast");
  if (!el) return;
  const border = tone === "error" ? "var(--abstain-border)" : "var(--verified-border)";
  const color = tone === "error" ? "var(--abstain-fg)" : "var(--verified-fg)";
  el.style.display = "block";
  el.style.borderColor = border;
  el.style.color = color;
  el.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
    <strong>${esc(message)}</strong>
    <button class="btn btn-sm" onclick="document.getElementById('global-toast').style.display='none'">Dismiss</button>
  </div>`;
}

function freshnessBadge(status, verifiedAt) {
  const label = verifiedAt ? `${status.toUpperCase()} · ${verifiedAt}` : status.toUpperCase();
  if (status === "stale") return `<span class="badge badge-abstain">${esc(label)}</span>`;
  if (status === "expiring_soon") return `<span class="badge badge-stale">${esc(label)}</span>`;
  return `<span class="badge badge-verified">${esc(label)}</span>`;
}

function formatAnswerWithMarkers(text) {
  const escaped = esc(text || "");
  return escaped.replace(/\[(\d+)\]/g, '<span class="cit-marker">[$1]</span>');
}

async function fetchJson(url, opts = {}) {
  const resp = await fetch(url, opts);
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
  return data;
}

async function initWorkbench() {
  const dateInput = document.getElementById("doc-verified-at");
  if (dateInput && !dateInput.value) {
    dateInput.value = new Date().toISOString().slice(0, 10);
  }

  await Promise.all([refreshHealthAndUsage(), refreshDocuments(), refreshQuestionnaireList()]);

  const params = new URLSearchParams(window.location.search);
  if (params.get("autoload") === "sample" && state.questionnaires.length === 0) {
    await loadSamplePacket();
  } else if (state.questionnaires.length > 0 && !state.activeQuestionnaire) {
    await selectQuestionnaire(state.questionnaires[0].id);
  }
}

async function refreshHealthAndUsage() {
  try {
    const [health, usage] = await Promise.all([
      fetchJson("/api/health"),
      fetchJson("/api/usage"),
    ]);
    state.health = health;
    const modeDesc = health.claude_api_configured
      ? `Live Anthropic Claude API (${health.claude_model}) with Ephemeral Prompt Caching + Strict Verifier`
      : "Local Deterministic Grounded Engine (set ANTHROPIC_API_KEY for live Claude synthesis) + Strict Verifier";
    document.getElementById("engine-status-line").textContent = modeDesc;
    document.getElementById("credit-meter-val").textContent =
      `$${Number(usage.month_spend_usd || 0).toFixed(4)} / $${Number(usage.credit_pool_usd || 200).toFixed(2)}`;
  } catch (err) {
    document.getElementById("engine-status-line").textContent = "Workbench connected.";
  }
}

async function refreshDocuments() {
  const data = await fetchJson("/api/library");
  state.documents = data.documents || [];
  renderLibrary();
}

function renderLibrary() {
  document.getElementById("doc-count").textContent = String(state.documents.length);
  const container = document.getElementById("library-list");
  if (!state.documents.length) {
    container.innerHTML = `<p style="font-size:13px;color:var(--ink-muted);margin:0;">No documents indexed yet.</p>`;
    return;
  }

  container.innerHTML = state.documents.map((doc) => {
    const previewItems = (doc.chunks_preview || []).slice(0, 3).map((ch) => `
      <div style="font-size:11.5px;padding:5px 7px;margin-top:5px;background:#fff;border:1px solid var(--rule);border-radius:3px;">
        <div style="display:flex;justify-content:space-between;gap:4px;font-family:var(--font-mono);color:var(--ink-secondary);">
          <span>${esc(ch.citation_code)} · ${esc(ch.section_path)}</span>
          ${freshnessBadge(ch.freshness_status, ch.verified_at)}
        </div>
        <div style="color:var(--ink-secondary);margin-top:2px;">${esc(ch.excerpt)}...</div>
      </div>
    `).join("");

    return `
      <div class="doc-item">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <strong style="font-size:13.5px;line-height:1.3;">${esc(doc.title)}</strong>
          <span class="badge badge-neutral">${esc(doc.file_format.toUpperCase())}</span>
        </div>
        <div class="doc-meta-row">
          <span>${doc.chunk_count} chunks · ${esc(doc.owner_name)}</span>
          ${freshnessBadge(doc.freshness_status, doc.verified_at)}
        </div>
        <div style="display:flex;gap:6px;margin-top:8px;">
          <button type="button" class="btn btn-sm" onclick="reverifyDocument('${esc(doc.id)}')">Mark Verified Today</button>
          <button type="button" class="btn btn-sm btn-danger-outline" onclick="deleteDocument('${esc(doc.id)}')">Remove</button>
        </div>
        <details style="margin-top:8px;">
          <summary style="cursor:pointer;font-size:12px;color:var(--accent-navy);font-weight:600;">Inspect chunk provenance</summary>
          ${previewItems}
        </details>
      </div>
    `;
  }).join("");
}

async function uploadLibraryDoc(ev) {
  ev.preventDefault();
  const fileEl = document.getElementById("doc-file");
  if (!fileEl.files || !fileEl.files[0]) return;
  const f = fileEl.files[0];
  const btn = document.getElementById("doc-upload-btn");
  btn.disabled = true;
  btn.textContent = "Indexing chunks...";

  try {
    const file_b64 = await fileToBase64(f);
    const payload = {
      filename: f.name,
      file_b64,
      title: document.getElementById("doc-title").value.trim(),
      doc_category: document.getElementById("doc-category").value,
      owner_name: document.getElementById("doc-owner").value.trim(),
      verified_at: document.getElementById("doc-verified-at").value,
      review_cycle_days: Number(document.getElementById("doc-cycle").value || 180),
    };
    const res = await fetchJson("/api/library/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    fileEl.value = "";
    document.getElementById("doc-title").value = "";
    await refreshDocuments();
    showToast(`Indexed "${res.document.title}" (${res.document.chunk_count} provenance chunks).`);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Index Into Evidence Vault";
  }
}

async function reverifyDocument(docId) {
  try {
    await fetchJson(`/api/library/${encodeURIComponent(docId)}/reverify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    await refreshDocuments();
    if (state.activeQuestionnaire) {
      await selectQuestionnaire(state.activeQuestionnaire.id);
    }
    showToast("Document & chunk verification dates refreshed to today.");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteDocument(docId) {
  try {
    await fetchJson(`/api/library/${encodeURIComponent(docId)}`, { method: "DELETE" });
    await refreshDocuments();
    showToast("Document removed from Evidence Vault.");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function refreshQuestionnaireList() {
  const data = await fetchJson("/api/questionnaires");
  state.questionnaires = data.questionnaires || [];
  const sel = document.getElementById("qnr-selector");
  const currentVal = state.activeQuestionnaire ? state.activeQuestionnaire.id : "";
  sel.innerHTML = '<option value="">Select questionnaire...</option>' +
    state.questionnaires.map((q) =>
      `<option value="${esc(q.id)}" ${q.id === currentVal ? "selected" : ""}>${esc(q.title)} (${q.answered_count + q.stale_citation_count}/${q.question_count} cited)</option>`
    ).join("");
}

async function selectQuestionnaire(qnrId) {
  if (!qnrId) return;
  const qnr = await fetchJson(`/api/questionnaires/${encodeURIComponent(qnrId)}`);
  state.activeQuestionnaire = qnr;
  updateExportLinks(qnr.id);
  renderActiveQuestionnaire();
  await refreshQuestionnaireList();
}

function updateExportLinks(qnrId) {
  document.getElementById("export-xlsx-btn").href = `/api/questionnaires/${encodeURIComponent(qnrId)}/export?format=xlsx`;
  document.getElementById("export-docx-btn").href = `/api/questionnaires/${encodeURIComponent(qnrId)}/export?format=docx`;
  document.getElementById("export-pdf-btn").href = `/api/questionnaires/${encodeURIComponent(qnrId)}/export?format=pdf`;
}

function guardExport(ev) {
  if (!state.activeQuestionnaire) {
    ev.preventDefault();
    showToast("Load the Sample RFP or upload a questionnaire before exporting.", "error");
    return false;
  }
  return true;
}

async function loadSamplePacket() {
  const btn = document.getElementById("load-sample-btn");
  btn.disabled = true;
  btn.textContent = "Loading Vault & RFP...";
  try {
    const res = await fetchJson("/api/sample/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    state.activeQuestionnaire = res.questionnaire;
    await Promise.all([refreshDocuments(), refreshQuestionnaireList(), refreshHealthAndUsage()]);
    updateExportLinks(res.questionnaire.id);
    renderActiveQuestionnaire();
    showToast("Loaded HarborVault multi-format Knowledge Library (PDF, DOCX, MD, CSV) & Acme Commercial Bank RFP.");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Load Sample Vault & Acme RFP";
  }
}

async function uploadQuestionnaire(ev) {
  ev.preventDefault();
  const fileEl = document.getElementById("qnr-file");
  const pasteVal = document.getElementById("qnr-paste").value.trim();
  if ((!fileEl.files || !fileEl.files[0]) && !pasteVal) {
    showToast("Upload an Excel/CSV/DOCX file or paste questions.", "error");
    return;
  }
  const btn = document.getElementById("qnr-submit-btn");
  btn.disabled = true;
  btn.textContent = "Verifying & Citing...";

  try {
    let payload = {
      title: document.getElementById("qnr-title").value.trim(),
      client_name: document.getElementById("qnr-client").value.trim(),
    };
    if (fileEl.files && fileEl.files[0]) {
      const f = fileEl.files[0];
      payload.filename = f.name;
      payload.file_b64 = await fileToBase64(f);
    } else {
      payload.raw_text = pasteVal;
    }

    const res = await fetchJson("/api/questionnaires/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.activeQuestionnaire = res.questionnaire;
    fileEl.value = "";
    await Promise.all([refreshQuestionnaireList(), refreshHealthAndUsage()]);
    updateExportLinks(res.questionnaire.id);
    renderActiveQuestionnaire();
    showToast(`Processed ${res.questionnaire.question_count} questions with strict citation verification.`);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Answer With Strict Citations";
  }
}

function setFilter(f) {
  state.activeFilter = f;
  renderActiveQuestionnaire();
}

function renderActiveQuestionnaire() {
  const ws = document.getElementById("questionnaire-workspace");
  const qnr = state.activeQuestionnaire;
  if (!qnr) return;

  const qs = qnr.questions || [];
  const approvedCount = qs.filter((q) => q.reviewer_approved).length;
  const filtered = qs.filter((q) => {
    if (state.activeFilter === "answered") return q.status === "answered" || q.status === "sme_resolved";
    if (state.activeFilter === "abstained") return q.status === "abstained";
    if (state.activeFilter === "stale") return q.status === "needs_refresh";
    if (state.activeFilter === "pending_signoff") return !q.reviewer_approved;
    return true;
  });

  const kpis = `
    <div class="kpi-strip">
      <div class="kpi-tile"><div class="num">${qs.length}</div><div class="lbl">Total Questions</div></div>
      <div class="kpi-tile"><div class="num" style="color:var(--verified-fg);">${qnr.answered_count + qnr.sme_resolved_count}</div><div class="lbl">Verified &amp; Resolved</div></div>
      <div class="kpi-tile"><div class="num" style="color:var(--stale-fg);">${qnr.stale_citation_count}</div><div class="lbl">Stale Evidence Alerts</div></div>
      <div class="kpi-tile"><div class="num" style="color:var(--abstain-fg);">${qnr.abstained_count}</div><div class="lbl">Abstained → SME</div></div>
      <div class="kpi-tile"><div class="num">${approvedCount}/${qs.length}</div><div class="lbl">Reviewer Approved</div></div>
    </div>
  `;

  const tabs = [
    ["all", `All (${qs.length})`],
    ["answered", `Verified (${qnr.answered_count + qnr.sme_resolved_count})`],
    ["stale", `Stale Citations (${qnr.stale_citation_count})`],
    ["abstained", `Abstained → SME (${qnr.abstained_count})`],
    ["pending_signoff", `Pending Sign-Off (${qs.length - approvedCount})`],
  ].map(([key, label]) =>
    `<button type="button" class="tab-pill ${state.activeFilter === key ? "active" : ""}" onclick="setFilter('${key}')">${esc(label)}</button>`
  ).join("");

  const cards = filtered.map((q) => renderQuestionCard(q)).join("");

  ws.innerHTML = `
    <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:12px;">
      <div>
        <h2 style="font-size:25px;margin-bottom:2px;">${esc(qnr.title)}</h2>
        <div style="font-size:12.5px;color:var(--ink-secondary);">
          Client: <strong>${esc(qnr.client_name || "Prospective Buyer")}</strong> · Source: <code>${esc(qnr.source_filename)}</code>
        </div>
      </div>
    </div>
    ${kpis}
    <div class="filter-tabs">${tabs}</div>
    ${cards || '<div class="paper-card"><p style="margin:0;color:var(--ink-muted);">No questions match this filter.</p></div>'}
  `;
}

function renderQuestionCard(q) {
  const isAbstained = q.status === "abstained";
  const isStale = q.status === "needs_refresh";
  const cardCls = isAbstained ? "is-abstained" : (isStale ? "is-stale" : "is-verified");

  let statusBadge = `<span class="badge badge-verified">VERIFIED CITATIONS</span>`;
  if (isAbstained) statusBadge = `<span class="badge badge-abstain">ABSTAINED · ASSIGNED TO SME</span>`;
  else if (isStale) statusBadge = `<span class="badge badge-stale">STALE SOURCE · REFRESH</span>`;
  else if (q.status === "sme_resolved") statusBadge = `<span class="badge badge-verified">SME RESOLVED</span>`;

  const mainAnswerHtml = isAbstained
    ? `<div class="abstain-callout">
         ${esc(q.answer_text)}
         <div style="font-weight:400;font-size:12.5px;margin-top:4px;">${esc(q.abstention_reason)}</div>
       </div>`
    : `<p class="q-answer-prose">${formatAnswerWithMarkers(q.answer_text)}</p>`;

  const approvalBtn = q.reviewer_approved
    ? `<button type="button" class="btn btn-sm" onclick="toggleApprove('${esc(q.id)}', false)">✓ Signed Off (${esc(q.approved_by || "Reviewer")})</button>`
    : `<button type="button" class="btn btn-sm" onclick="toggleApprove('${esc(q.id)}', true)">Sign Off Answer</button>`;

  let marginHtml = "";
  if (isAbstained) {
    marginHtml = `
      <p class="eyebrow" style="margin-bottom:6px;color:var(--abstain-fg);">SME Escalation &amp; Manual Resolution</p>
      <div style="font-size:12.5px;margin-bottom:8px;">Assigned Owner: <strong>${esc(q.assigned_sme || "Compliance Lead")}</strong></div>
      <label class="field-label" for="sme-ans-${esc(q.id)}">Enter verified SME answer to resolve abstention</label>
      <textarea id="sme-ans-${esc(q.id)}" rows="3" placeholder="Provide authoritative response (and optionally attach policy in library)..."></textarea>
      <input id="sme-note-${esc(q.id)}" type="text" placeholder="Reviewer note / ticket reference" value="${esc(q.sme_notes || "")}" style="margin-top:6px;margin-bottom:8px;" />
      <button type="button" class="btn btn-navy btn-sm" onclick="saveSmeResolution('${esc(q.id)}')">Save SME Answer</button>
    `;
  } else {
    const citCards = (q.citations || []).map((c) => `
      <div class="margin-cit-card ${c.freshness_status === "stale" ? "stale" : ""}">
        <div class="margin-cit-head">
          <span>${esc(c.citation_label)} <code>${esc(c.citation_code)}</code> · ${esc(c.document_title)}</span>
          ${freshnessBadge(c.freshness_status, c.verified_at)}
        </div>
        <div class="margin-cit-prov">${esc(c.section_path)} · Relevance ${(Number(c.relevance_score || 0) * 100).toFixed(0)}%</div>
        <blockquote class="margin-cit-quote">"${esc(c.quoted_excerpt)}"</blockquote>
      </div>
    `).join("");

    marginHtml = `
      <p class="eyebrow" style="margin-bottom:8px;">Inline Margin Citations (${(q.citations || []).length})</p>
      ${citCards || `<p style="font-size:12.5px;color:var(--ink-secondary);margin:0;">Resolved directly by SME (${esc(q.assigned_sme || "Reviewer")}). ${esc(q.sme_notes || "")}</p>`}
    `;
  }

  return `
    <article class="qa-brief-card ${cardCls}">
      <div class="qa-brief-grid">
        <div class="qa-main-col">
          <div class="qa-q-header">
            <span class="q-ref-code">${esc(q.external_id)}</span>
            <span class="badge badge-neutral">${esc(q.section_name)}</span>
            ${statusBadge}
          </div>
          <h3 class="q-text">${esc(q.question_text)}</h3>
          ${mainAnswerHtml}
          <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px;">
            ${approvalBtn}
            ${q.sme_notes ? `<span style="font-size:12px;color:var(--ink-muted);">Note: ${esc(q.sme_notes)}</span>` : ""}
          </div>
        </div>
        <aside class="qa-margin-col" aria-label="Source Citations">
          ${marginHtml}
        </aside>
      </div>
    </article>
  `;
}

async function toggleApprove(questionId, approved) {
  try {
    const qnr = await fetchJson(`/api/questions/${encodeURIComponent(questionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer_approved: approved, approved_by: "Compliance Reviewer" }),
    });
    state.activeQuestionnaire = qnr;
    renderActiveQuestionnaire();
    await refreshQuestionnaireList();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function saveSmeResolution(questionId) {
  const ans = document.getElementById(`sme-ans-${questionId}`).value.trim();
  const note = document.getElementById(`sme-note-${questionId}`).value.trim();
  if (!ans) {
    showToast("Enter an SME response before saving.", "error");
    return;
  }
  try {
    const qnr = await fetchJson(`/api/questions/${encodeURIComponent(questionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        answer_text: ans,
        sme_notes: note,
        resolve_abstention: true,
        reviewer_approved: true,
        approved_by: "Assigned SME",
      }),
    });
    state.activeQuestionnaire = qnr;
    renderActiveQuestionnaire();
    await refreshQuestionnaireList();
    showToast("SME resolution recorded and marked approved.");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function fileToBase64(file) {
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let bin = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(bin);
}

document.addEventListener("DOMContentLoaded", initWorkbench);
