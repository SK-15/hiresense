// HireSense UI. Vanilla JS, no build step. Sections: helpers, API, Run tab, Graph tab, Docs, Evaluation, boot.
// Every piece of text that comes from data (profiles, quotes, briefs) goes through esc() before it reaches innerHTML.

// ───────────────────────────── helpers ─────────────────────────────
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const chip = (text, kind) => `<span class="chip ${kind}">${esc(text)}</span>`;
const pct = (x, digits = 0) => (x * 100).toFixed(digits) + "%";
const fmt = (x, d = 3) => (typeof x === "number" ? x.toFixed(d) : esc(x));

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "content-type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
  return data;
}

// Tiny markdown renderer: headings, lists, tables, code fences, bold, inline code, links. Enough for our docs.
function markdown(src) {
  const inline = (t) => esc(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, text, url) => (/^https?:/.test(url) ? `<a href="${url}" target="_blank" rel="noopener">${text}</a>` : text));
  const lines = src.split("\n");
  let html = "", i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {                       // code fence
      const code = []; i++;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
      html += `<pre>${esc(code.join("\n"))}</pre>`; i++; continue;
    }
    if (/^#{1,4} /.test(line)) { const n = line.match(/^#+/)[0].length; html += `<h${n}>${inline(line.slice(n + 1))}</h${n}>`; i++; continue; }
    if (line.startsWith("|") && /^\|[\s:|-]+\|$/.test(lines[i + 1] || "")) {   // table
      const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = cells(line); i += 2; const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(cells(lines[i++]));
      html += "<table><tr>" + head.map((h) => `<th>${inline(h)}</th>`).join("") + "</tr>" +
        rows.map((r) => "<tr>" + r.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</table>";
      continue;
    }
    if (/^\s*([-*]|\d+\.) /.test(line)) {                // list (one level; nested items are shown inline)
      const ordered = /^\s*\d+\./.test(line); const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.) /.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.) /, ""));
      html += `<${ordered ? "ol" : "ul"}>${items.map((x) => `<li>${inline(x)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`; continue;
    }
    if (line.trim() === "") { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() !== "" && !/^(#{1,4} |```|\|)/.test(lines[i]) && !/^\s*([-*]|\d+\.) /.test(lines[i])) para.push(lines[i++]);
    html += `<p>${inline(para.join(" "))}</p>`;
  }
  return html;
}

// ───────────────────────────── tabs ─────────────────────────────
function showTab(name) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  if (name === "graph") drawGraph();
  if (name === "data") loadData();
  if (name === "decisions") loadDoc("decisions", "#decisions-body");
  if (name === "evaluation") loadEvaluation();
  if (name === "docs") loadDoc(currentDoc, "#doc-body");
}

// ───────────────────────────── RUN tab ─────────────────────────────
const STEPS = [["clarify", "Clarify the brief"], ["plan", "Approve the plan"], ["search", "Search, assess, adapt"], ["review", "Review the shortlist"], ["saved", "Saved"]];
const session = { id: null, snap: null, feedback: { reject: [], like: [], prefer: null } };

function resetSession() {
  Object.assign(session, { id: null, snap: null, feedback: { reject: [], like: [], prefer: null } });
  $("#pending").innerHTML = ""; $("#results").innerHTML = ""; $("#session-line").textContent = "No session yet."; renderStepper();
}

function stepIndex(snap) {
  if (!snap) return -1;
  const map = { awaiting_clarification: 0, awaiting_plan_approval: 1, awaiting_review: 3, awaiting_requirement_change: 3, saved: 4, rejected: 4, aborted: 1 };
  return map[snap.status] ?? 2;
}

function renderStepper() {
  const at = stepIndex(session.snap);
  $("#stepper").innerHTML = STEPS.map(([, label], i) => `<li class="${at < 0 ? "" : i < at ? "done" : i === at ? "current" : ""}">${esc(label)}</li>`).join("");
}

async function startSession() {
  const brief = $("#brief-text").value.trim();
  if (brief.length < 10) return alert("Please enter a brief (at least 10 characters).");
  resetSession();
  setBusy(true);
  try { applySnapshot(await api("/sessions", { method: "POST", body: { brief } })); }
  catch (e) { showError(e); } finally { setBusy(false); }
}

// Send one human action to the agent and re-render. `path` is the endpoint under /sessions/{id}.
async function act(path, body = {}) {
  setBusy(true);
  try { applySnapshot(await api(`/sessions/${session.id}/${path}`, { method: "POST", body })); }
  catch (e) { showError(e); } finally { setBusy(false); }
}

function setBusy(busy) {
  document.querySelectorAll("button").forEach((b) => { if (b.dataset.tab === undefined) b.disabled = busy; });
  document.body.style.cursor = busy ? "progress" : "";
}
function showError(e) { $("#pending").insertAdjacentHTML("afterbegin", `<div class="callout bad">${esc(e.message)}</div>`); }

async function applySnapshot(snap) {
  session.snap = snap; session.id = snap.session_id;
  $("#session-line").textContent = `Session ${snap.session_id} · ${snap.status} · ${snap.candidates} candidates seen · ${snap.steps} steps`;
  renderStepper();
  const pending = snap.pending;
  const el = $("#pending");
  if (pending?.type === "clarify") el.innerHTML = clarifyCard(pending);
  else if (pending?.type === "plan_approval") el.innerHTML = planCard(pending.plan);
  else if (pending?.type === "requirement_change") el.innerHTML = requirementChangeCard(pending);
  else if (pending?.type === "review") el.innerHTML = reviewBar(pending);
  else el.innerHTML = finishedCard(snap);
  if (["awaiting_review", "awaiting_requirement_change", "saved", "rejected", "approved_nothing_to_save"].includes(snap.status)) await renderResults();
  else $("#results").innerHTML = "";
}

// ---- gate cards
function clarifyCard(p) {
  return `<div class="card"><h2>The agent needs a bit more information</h2>
    <p class="hint">Your brief leaves these open (${esc(p.unknowns.join(", ") || "details")}). Answer in one box, or skip and let the agent proceed with stated assumptions.</p>
    <ol>${p.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ol>
    <textarea id="clarify-answers" rows="3" placeholder="e.g. Java or Python backend in production, at least 3 years, Bengaluru"></textarea>
    <div class="row"><button class="primary" onclick="submitClarify(false)">Send answers</button><button onclick="submitClarify(true)">Skip</button></div></div>`;
}
window.submitClarify = (skip) => act("clarify", { answers: skip ? [] : [$("#clarify-answers").value.trim()].filter(Boolean), skip });

function planCard(plan) {
  const reqs = plan.requirements;
  const detail = (m) => m.any ? m.any.join(" | ") : m.type === "years" ? `${m.min} to ${m.max >= 40 ? "any" : m.max}` : m.pattern ? "pattern" : "";
  return `<div class="card"><h2>Approve the plan</h2>
    <p class="hint">Nothing is searched until you approve. Must-haves are hard requirements: a candidate must meet every one to be shortlisted.</p>
    <h3>Must-have requirements</h3>
    <table><tr><th>Requirement</th><th>Type</th><th>Accepts</th></tr>${reqs.must.map((m) => `<tr><td>${esc(m.label)}</td><td>${esc(m.type)}</td><td>${esc(detail(m))}</td></tr>`).join("")}</table>
    ${reqs.preferred.length ? `<h3>Preferences (affect ranking only)</h3>${reqs.preferred.map((p) => chip(p, "info")).join("")}` : ""}
    ${plan.inferred.length ? `<h3>Inferred capabilities</h3>${plan.inferred.map((p) => chip(p, "info")).join("")}` : ""}
    ${plan.assumptions.length ? `<div class="callout warn"><b>Assumptions to confirm:</b><br>${plan.assumptions.map(esc).join("<br>")}</div>` : ""}
    ${plan.unknowns.length ? `<div class="callout info"><b>Still unknown:</b> ${esc(plan.unknowns.join(", "))}</div>` : ""}
    <h3>Scoring weights (%)</h3>${weightBars(plan.weights)}
    <h3>Search plan</h3>
    <p class="hint">First search: ${esc(plan.first_search.mode)}, top ${plan.first_search.k}. If too few strong candidates the agent may use: ${plan.strategy_menu.filter((s) => s !== "stop").map((s) => `<code>${esc(s)}</code>`).join(", ")}.
    It stops at: ${esc(plan.stop_conditions.enough)}, ${plan.stop_conditions.max_loops} searches, or ${plan.stop_conditions.max_steps} steps.</p>
    <details><summary>Edit requirements (advanced, JSON)</summary><textarea id="spec-edit" rows="10">${esc(JSON.stringify(reqs.must, null, 2))}</textarea></details>
    <div class="row"><button class="primary" onclick="submitPlan(true)">Approve and search</button><button class="danger" onclick="submitPlan(false)">Abort</button></div></div>`;
}
window.submitPlan = (approved) => {
  const body = { approved };
  if (approved) {
    const original = JSON.stringify(session.snap.pending.plan.requirements.must, null, 2);
    const edited = $("#spec-edit").value;
    if (edited !== original) {
      try { body.spec_edit = { must: JSON.parse(edited) }; } catch { return alert("The edited requirements are not valid JSON."); }
    }
  }
  act("plan", body);
};

function requirementChangeCard(p) {
  return `<div class="card"><h2>Approve a change to a mandatory requirement?</h2>
    <div class="callout warn">${esc(p.warning)}</div>
    <pre>${esc(JSON.stringify(p.change.kind === "adopt_scenario" ? p.change.summary : p.change.edit, null, 2))}</pre>
    <div class="row"><button class="primary" onclick="act('requirement-change', {approved: true})">Approve change</button>
    <button onclick="act('requirement-change', {approved: false})">Decline</button></div></div>`;
}
window.act = act;

function reviewBar(p) {
  const f = session.feedback;
  const queued = [...f.reject.map((r) => chip(`reject ${r.id} (${r.reason})`, "bad")), ...f.like.map((id) => chip(`pin ${id}`, "ok")), ...(f.prefer ? [chip(`weight ${f.prefer.dimension} ${f.prefer.delta > 0 ? "+" : ""}${f.prefer.delta}`, "info")] : [])];
  const dims = ["experience", "skills", "education", "progression", "domain", "project_depth", "impact"];
  return `<div class="card"><h2>Your decision (review round ${p.round + 1})</h2>
    <p class="hint">Approve to save, reject to discard, or send feedback to re-rank for this session. Feedback is session-local reranking, not model learning.</p>
    <div>${queued.join("") || '<span class="hint">No feedback queued. Use the buttons on a candidate below, or add a weighting preference here.</span>'}</div>
    <div class="row"><select id="prefer-dim" style="width:auto"><option value="">Weighting preference...</option>${dims.map((d) => `<option>${d}</option>`).join("")}</select>
      <select id="prefer-delta" style="width:auto"><option value="5">+5</option><option value="10">+10</option><option value="-5">-5</option></select>
      <button onclick="queuePreference()">Add</button></div>
    <div class="row"><button onclick="sendFeedback()" ${queued.length ? "" : "disabled"}>Re-rank with feedback</button>
      <button class="primary" onclick="act('approve')">Approve and save shortlist</button><button class="danger" onclick="act('reject')">Reject all</button></div></div>`;
}
window.queuePreference = () => {
  const dimension = $("#prefer-dim").value; if (!dimension) return;
  session.feedback.prefer = { dimension, delta: Number($("#prefer-delta").value) }; applySnapshot(session.snap);
};
window.sendFeedback = async () => {
  const f = session.feedback, body = { feedback: { reject: f.reject, like: f.like, ...(f.prefer ? { prefer: f.prefer } : {}) } };
  session.feedback = { reject: [], like: [], prefer: null }; await act("refine", body);
};
function onCandidateAction(event) {
  const button = event.target.closest("button[data-action]"); if (!button) return;
  const id = button.dataset.id;
  if (button.dataset.action === "reject") session.feedback.reject.push({ id, reason: button.closest(".candidate").querySelector("[data-role=reason]").value });
  if (button.dataset.action === "like" && !session.feedback.like.includes(id)) session.feedback.like.push(id);
  applySnapshot(session.snap);
}
window.adoptScenario = () => act("refine", { feedback: {}, adopt_scenario: "B_relaxed" });

function finishedCard(snap) {
  const text = { saved: "Shortlist approved and saved.", rejected: "Shortlist rejected. Nothing was saved.", aborted: "Plan not approved. Nothing was searched.",
                 approved_nothing_to_save: "Approved, but there was nothing to save." }[snap.status] || snap.status;
  return `<div class="card"><h2>${esc(text)}</h2><p class="hint">Start another session from the left, or open the Graph tab to see this session's path.</p></div>`;
}

// ---- results
async function renderResults() {
  const [res, traces] = await Promise.all([api(`/sessions/${session.id}/result`), api(`/sessions/${session.id}/traces`)]);
  const html = [];
  if (res.warning) html.push(`<div class="callout bad">${esc(res.warning)}</div>`);
  (res.notes || []).forEach((n) => html.push(`<div class="callout info">${esc(n)}</div>`));
  html.push(`<div class="card"><h2>Shortlist (${res.shortlist.length} qualified)</h2>
    <p class="hint">Qualified means every must-have is met with a quote from the profile. ${res.assessed} candidates were assessed.${res.stop_reason ? ` Search stopped: ${esc(res.stop_reason)}.` : ""}</p>
    ${res.shortlist.map((c, i) => candidateCard(c, i + 1, res.spec)).join("") || '<p class="hint">No candidate met every must-have.</p>'}</div>`);
  if (res.scenarios) html.push(scenarioCard(res.scenarios));
  if (res.provisional.length) html.push(`<div class="card"><h2>Provisional (${res.provisional.length}): nothing failed, but something is unverified</h2>${res.provisional.map((c) => candidateCard(c, null, res.spec, true)).join("")}</div>`);
  if (res.excluded.length) html.push(`<div class="card"><details><summary>Excluded (${res.n_excluded}): known failures of a must-have</summary>
    <table><tr><th>Candidate</th><th>Failed requirement(s)</th></tr>${res.excluded.map((e) => `<tr><td>${esc(e.id)}</td><td>${e.failed.map((f) => chip(f, "bad")).join("")}</td></tr>`).join("")}</table></details></div>`);
  html.push(strategyCard(res.strategy_history));
  html.push(traceCard(traces));
  if (res.saved?.length) html.push(`<div class="card"><h2>Saved</h2><p>${res.saved[0].shortlist.map((c) => chip(c.id, "ok")).join("")}</p></div>`);
  $("#results").innerHTML = html.join("");
}

function candidateCard(c, rank, spec, compact = false) {
  const labelOf = Object.fromEntries(spec.must.map((m) => [m.id, m.label]));
  const dims = Object.entries(c.dims).map(([k, v]) =>
    `<span>${esc(k.replace("_", " "))}</span><div class="bar ${v >= 4 ? "good" : v === 0 ? "bad" : ""}"><i style="width:${v == null ? 0 : (v / 5) * 100}%"></i></div><span>${v == null ? "n/a" : v}</span>`).join("");
  const verdicts = c.verdicts.map((v) => `<div>${chip(v.verdict.replace("_", " "), v.verdict)}<b>${esc(labelOf[v.must] || v.must)}</b>
    ${v.quote ? `<span class="quote">“${esc(v.quote)}”</span> <span class="hint">[${esc(v.source)}]</span>` : ""}</div>`).join("");
  // Buttons carry the id in a data attribute (never inside an inline handler); see the click listener in boot().
  const actions = rank ? `<div class="row"><select data-role="reason" style="width:auto"><option value="needs_more_depth">needs more depth</option><option value="wrong_domain">wrong domain</option><option value="weak_impact">weak impact</option><option value="not_a_fit">not a fit</option></select>
    <button class="danger" data-action="reject" data-id="${esc(c.id)}">Reject</button><button data-action="like" data-id="${esc(c.id)}">Pin to top</button></div>` : "";
  return `<div class="card candidate"><span class="score">${c.weighted}</span>
    <h3 style="margin-top:0">${rank ? `#${rank} ` : ""}${esc(c.id)} <span class="meta">${esc(c.name || "")}</span></h3>
    <div>${esc(c.rationale)}</div>${compact ? "" : `<div class="dims">${dims}</div>`}<div class="verdicts">${verdicts}</div>
    <div>${c.uncertainty.map((u) => chip(u, u === "none flagged" ? "ok" : "warn")).join("")}</div>${actions}</div>`;
}

function scenarioCard(s) {
  const b = s.B_relaxed, ch = b.requirements_changed;
  return `<div class="card"><h2>Scenario comparison (hard to fill)</h2>
    <table><tr><th></th><th>A: strict</th><th>B: relaxed</th></tr>
    <tr><td>Requirement</td><td>as written</td><td><b>${esc(ch.must)}</b> also accepts ${ch.added_adjacent.map((a) => chip(a, "warn")).join("")}</td></tr>
    <tr><td>Qualified candidates</td><td>${s.A_strict.qualified}</td><td>${b.qualified}</td></tr>
    <tr><td>Top picks</td><td>${s.A_strict.top.map(esc).join(", ") || "-"}</td><td>${b.top.map(esc).join(", ") || "-"}</td></tr></table>
    ${b.new_candidates.map((n) => `<div class="callout warn"><b>${esc(n.id)}</b> (score ${n.weighted}): ${esc(n.trade_off)}.<br><span class="quote">“${esc(n.evidence)}”</span></div>`).join("")}
    <p class="hint">${esc(b.needs_approval)}. The agent never relaxes a must-have by itself.</p>
    <button onclick="adoptScenario()">Propose adopting B (asks for your approval)</button></div>`;
}

function strategyCard(history) {
  if (!history?.length) return "";
  return `<div class="card"><h2>How the search adapted</h2><div class="timeline">${history.map((h) => {
    const o = h.observation;
    return `<div><b>Loop ${h.loop}:</b> ${chip(h.action, h.action === "stop" ? "ok" : "info")} <span class="hint">decided by ${esc(h.by)}</span><br>${esc(h.reason)}
      <br><span class="hint">saw ${o.n_candidates} candidates · ${o.n_qualified} qualified · ${o.n_provisional} provisional · ${o.new_candidates} new this loop</span></div>`;
  }).join("")}</div></div>`;
}

function traceCard(t) {
  const rows = t.traces.map((r) => `<tr><td>${esc(r.node)}</td><td>${esc(r.action)}</td><td>${r.ms.toFixed(0)} ms</td><td>${r.tokens_in + r.tokens_out || ""}</td>
    <td><code>${esc(JSON.stringify(r.decision ?? r.output ?? "").slice(0, 140))}</code></td></tr>`).join("");
  return `<div class="card"><details><summary>Trace log (${t.count} events · ${t.totals.ms.toFixed(0)} ms · ${t.totals.tokens_in + t.totals.tokens_out} LLM tokens · $${t.totals.cost})</summary>
    <table><tr><th>Node</th><th>Action</th><th>Time</th><th>Tokens</th><th>Decision / output</th></tr>${rows}</table></details></div>`;
}

function weightBars(weights) {
  return `<div class="dims">${Object.entries(weights).map(([k, v]) => `<span>${esc(k.replace("_", " "))}</span><div class="bar"><i style="width:${Math.min(100, v * 2.5)}%"></i></div><span>${(+v).toFixed(1)}</span>`).join("")}</div>`;
}

// ───────────────────────────── STEPS tab ─────────────────────────────
// One card per pipeline step: what it does, the decision we took, why, what we rejected, and live numbers where they exist.
async function loadSteps() {
  const el = $("#steps-body");
  const steps = await fetch("steps.json").then((r) => r.json());
  const [ev, nli] = await Promise.all([api("/eval").catch(() => null), api("/nli").catch(() => null)]);
  const live = {
    stress: () => ev && `<div class="callout info"><b>Measured (unseen stress cases, n=${ev.stress.test2.n}):</b> keyword ${pct(ev.stress.test2.baseline_literal.acc)}, rules ${pct(ev.stress.test2.rules.acc)}, trained classifier ${pct(ev.stress.test2.classifier.acc)}. False "met": ${ev.stress.test2.rules.false_met} for rules, ${ev.stress.test2.classifier.false_met} for the classifier.</div>`,
    nli: () => nli ? `<div class="callout warn"><b>Measured: does NLI help?</b> (model ${esc(nli.nli_model)})
      ${Object.entries(nli.sets).map(([k, rows]) => `<table><tr><th>${esc(k)}</th><th>Accuracy</th><th>False "met"</th></tr>${rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${pct(r.acc)}</td><td>${r.false_met}/${r.n}</td></tr>`).join("")}</table>`).join("")}
      <p>${esc(nli.verdict)} Cost: about ${nli.ms_per_sentence_pair} ms per sentence pair on CPU.</p></div>` : `<p class="hint">Run <code>make nli</code> to produce the NLI measurement.</p>`,
  };
  el.innerHTML = `<h2>Step by step: what happens and what we decided</h2>
    <p class="hint">Follow the pipeline top to bottom. Each card: what the step does, the decision, why, and what we rejected.</p>` +
    steps.map((s) => `<div class="card step"><div class="step-head"><span class="step-n">${s.n}</span><h3>${esc(s.title)}</h3><code>${esc(s.file)}</code></div>
      <p>${esc(s.does)}</p>
      <dl><dt>Decision</dt><dd>${esc(s.decision)}</dd><dt>Why</dt><dd>${esc(s.why)}</dd><dt>Rejected</dt><dd>${esc(s.rejected)}</dd></dl>
      ${s.live && live[s.live] ? (live[s.live]() || "") : ""}</div>`).join("");
}

// ───────────────────────────── DATA tab ─────────────────────────────
// Browse every dataset we created: profiles (with messy-case tags), briefs and their gold requirements, labels, stress cases.
const DATA = { loaded: false, view: "profiles", profiles: [], meta: {}, briefs: [], specs: {}, labels: null, stress: [], filter: "", tag: "", brief: "", openId: null };

async function loadData() {
  if (DATA.loaded) return renderData();
  [DATA.profiles, DATA.meta, DATA.briefs, DATA.specs, DATA.labels, DATA.stress] =
    await Promise.all(["profiles", "meta", "briefs", "specs", "labels", "stress"].map((n) => api(`/data/${n}`)));
  DATA.loaded = true; renderData();
}

const messyTags = (id) => (DATA.meta[id] || []).filter((t) => !t.startsWith("arch:") && !t.startsWith("company_kind:"));

function dataSummary() {
  const jobs = DATA.profiles.reduce((n, p) => n + (p.jobs || []).length, 0);
  const tagCount = {};
  Object.keys(DATA.meta).forEach((id) => messyTags(id).forEach((t) => { tagCount[t] = (tagCount[t] || 0) + 1; }));
  const v = {}; DATA.labels.items.forEach((i) => i.verdicts.forEach((x) => { v[x.verdict] = (v[x.verdict] || 0) + 1; }));
  const split = {}; DATA.labels.items.forEach((i) => { split[i.split] = (split[i.split] || 0) + 1; });
  const st = {}; DATA.stress.forEach((c) => { st[c.split] = (st[c.split] || 0) + 1; });
  return `<div class="stats">
      <div class="stat"><b>${DATA.profiles.length}</b><span>profiles (${jobs} jobs). Script-generated, seed 42, as-of 2026-12</span></div>
      <div class="stat"><b>${DATA.briefs.length}</b><span>briefs: clear, vague, complex, hard-to-fill, transferable</span></div>
      <div class="stat"><b>${DATA.labels.items.length}</b><span>labelled profiles: ${Object.entries(split).map(([k, n]) => `${k} ${n}`).join(", ")}</span></div>
      <div class="stat"><b>${DATA.stress.length}</b><span>hand-written stress cases: ${Object.entries(st).map(([k, n]) => `${k} ${n}`).join(", ")}</span></div></div>
    <h3>Messy cases planted in the profiles</h3>
    <p>${Object.entries(tagCount).sort((a, b) => b[1] - a[1]).map(([t, n]) => chip(`${t.replace(/_/g, " ")}: ${n}`, "info")).join("")}</p>
    <h3>Label verdicts (${Object.values(v).reduce((a, b) => a + b, 0)})</h3>
    <p>${Object.entries(v).map(([k, n]) => chip(`${k}: ${n}`, k)).join("")}</p>
    <p class="hint">Files: <code>data/profiles.json</code>, <code>briefs.json</code>, <code>brief_specs.json</code>, <code>labels/labels.json</code>, <code>stress_cases.json</code>, <code>generation_meta.json</code> (hidden tags, never read by the agent), <code>asof.txt</code>.</p>`;
}

function profilesView() {
  const q = DATA.filter.toLowerCase();
  const rows = DATA.profiles.filter((p) => (!DATA.tag || (DATA.meta[p.id] || []).includes(DATA.tag)) &&
    (!q || JSON.stringify(p).toLowerCase().includes(q)));
  const tags = [...new Set(Object.values(DATA.meta).flat())].filter((t) => !t.startsWith("arch:") && !t.startsWith("company_kind:")).sort();
  const open = DATA.profiles.find((p) => p.id === DATA.openId);
  return `<div class="row"><input id="data-q" placeholder="Search name, skill, company, text..." value="${esc(DATA.filter)}">
      <select id="data-tag"><option value="">All messy-case tags</option>${tags.map((t) => `<option ${t === DATA.tag ? "selected" : ""} value="${esc(t)}">${esc(t)}</option>`).join("")}</select>
      <span class="hint">${rows.length} of ${DATA.profiles.length}</span></div>
    ${open ? profileDetail(open) : ""}
    <div class="scroll"><table><tr><th>ID</th><th>Name</th><th>Title</th><th>City</th><th>Yrs</th><th>Jobs</th><th>Messy tags</th></tr>
    ${rows.slice(0, 150).map((p) => `<tr class="clickable" data-pid="${esc(p.id)}"><td>${esc(p.id)}</td><td>${esc(p.name)}</td><td>${esc(p.title)}</td><td>${esc(p.city)}</td><td>${esc(p.years_experience)}</td><td>${(p.jobs || []).length}</td><td>${messyTags(p.id).map((t) => chip(t.replace(/_/g, " "), "warn")).join("")}</td></tr>`).join("")}</table></div>
    ${rows.length > 150 ? `<p class="hint">Showing first 150. Narrow with search or a tag.</p>` : ""}`;
}

function profileDetail(p) {
  return `<div class="card"><h3>${esc(p.id)}: ${esc(p.name)} <span class="hint">${esc(p.title)}, ${esc(p.city)}, ${esc(p.years_experience)} yrs</span></h3>
    <p>${esc(p.summary)}</p><p>${(p.skills || []).map((s) => chip(s, "info")).join("")}</p>
    ${messyTags(p.id).length ? `<p>Planted: ${messyTags(p.id).map((t) => chip(t.replace(/_/g, " "), "warn")).join("")}</p>` : ""}
    <table><tr><th>Company</th><th>Title</th><th>Start</th><th>End</th><th>Description</th></tr>
    ${(p.jobs || []).map((j) => `<tr><td>${esc(j.company)}</td><td>${esc(j.title)}</td><td>${esc(j.start)}</td><td>${esc(j.end ?? "current")}</td><td>${esc(j.description)}</td></tr>`).join("")}</table></div>`;
}

function briefsView() {
  return DATA.briefs.map((b) => `<div class="card"><h3>${esc(b.id)} ${chip(b.kind.replace(/_/g, " "), "info")}</h3><p>${esc(b.text)}</p>
    <p class="hint">Gold requirements (used only by the evaluation):</p>
    <table><tr><th>Must-have</th><th>Type</th><th>Accepts</th></tr>${((DATA.specs[b.id] || {}).must || []).map((m) => `<tr><td>${esc(m.label || m.id)}</td><td>${esc(m.type)}</td><td>${esc((m.any || []).join(", ") || (m.min !== undefined ? `${m.min} to ${m.max}` : m.pattern || ""))}</td></tr>`).join("")}</table></div>`).join("");
}

function labelsView() {
  const items = DATA.labels.items.filter((i) => !DATA.brief || i.brief === DATA.brief);
  return `<div class="row"><select id="data-brief"><option value="">All briefs</option>${DATA.briefs.map((b) => `<option ${b.id === DATA.brief ? "selected" : ""} value="${esc(b.id)}">${esc(b.id)}</option>`).join("")}</select>
    <span class="hint">${items.length} labelled profiles. Reviewed by an AI reviewer, not a human (${esc(DATA.labels.review.note || "")})</span></div>
    <div class="scroll"><table><tr><th>Brief</th><th>Profile</th><th>Split</th><th>Verdicts (hover for the quote)</th></tr>
    ${items.map((i) => `<tr><td>${esc(i.brief)}</td><td>${esc(i.profile)}</td><td>${chip(i.split, i.split === "heldout" ? "warn" : "info")}</td><td>${i.verdicts.map((v) => `<span title="${esc(v.quote || "")}">${chip(`${v.must}: ${v.verdict}`, v.verdict)}</span>`).join("")}</td></tr>`).join("")}</table></div>`;
}

function stressView() {
  return `<p class="hint">Hand-written single-sentence cases. Truth is our judgement, not produced by the rules. dev = used to train, test1 = seen while debugging, test2 = never inspected.</p>
    <div class="scroll"><table><tr><th>ID</th><th>Split</th><th>Skill</th><th>Evidence text</th><th>Truth</th></tr>
    ${DATA.stress.map((c) => `<tr><td>${esc(c.id)}</td><td>${esc(c.split)}</td><td>${esc(c.skill)}</td><td>${esc(c.text)}</td><td>${chip(c.truth, c.truth)}</td></tr>`).join("")}</table></div>`;
}

function renderData() {
  const views = { summary: ["Summary", dataSummary], profiles: ["Profiles", profilesView], briefs: ["Briefs and requirements", briefsView], labels: ["Labels", labelsView], stress: ["Stress cases", stressView] };
  $("#data-body").innerHTML = `<h2>All the data we created</h2>
    <div class="row subtabs">${Object.entries(views).map(([k, [n]]) => `<button data-dview="${k}" class="${k === DATA.view ? "primary" : "ghost"}">${n}</button>`).join("")}</div>
    <div id="data-view">${views[DATA.view][1]()}</div>`;
}

function onDataEvent(e) {
  const t = e.target;
  if (t.dataset.dview) { DATA.view = t.dataset.dview; return renderData(); }
  const tr = t.closest("tr[data-pid]");
  if (tr) { DATA.openId = DATA.openId === tr.dataset.pid ? null : tr.dataset.pid; renderData(); window.scrollTo({ top: 0, behavior: "smooth" }); return; }
  if (t.id === "data-tag") { DATA.tag = t.value; renderData(); }
  if (t.id === "data-brief") { DATA.brief = t.value; renderData(); }
}

// ───────────────────────────── GRAPH tab ─────────────────────────────
// Fixed layout (x, y) per node; the EDGES come from the API so the picture follows the code.
const LAYOUT = {
  __start__: [70, 40], parse: [70, 120], clarify: [70, 230], plan: [240, 120], plan_approval: [410, 120], search: [580, 120], assess: [750, 120],
  strategy: [750, 240], finalize: [580, 240], review: [410, 240], requirement_change: [240, 240], feedback: [410, 360], save: [580, 360], __end__: [750, 360],
};
const NODE_W = 128, NODE_H = 38;

async function drawGraph() {
  const g = await api("/graph");
  let visited = new Set(), current = null;
  if (session.id) {
    const [tr, snap] = await Promise.all([api(`/sessions/${session.id}/traces`), api(`/sessions/${session.id}`)]);
    tr.traces.forEach((t) => visited.add(t.node));
    current = { awaiting_clarification: "clarify", awaiting_plan_approval: "plan_approval", awaiting_review: "review", awaiting_requirement_change: "requirement_change" }[snap.status];
  }
  const edge = (e) => {
    const [x1, y1] = LAYOUT[e.from], [x2, y2] = LAYOUT[e.to];
    if (e.from === e.to) return `<path class="edge conditional" d="M${x1 + 40},${y1 - NODE_H / 2} c30,-40 70,-40 40,${NODE_H / 2 - 4}" marker-end="url(#arrow)"/>`;
    const dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy) || 1;
    // start/end on the box border so arrowheads are visible
    const t = (w, h) => Math.min(w / 2 / (Math.abs(dx) / len || 1e-6), h / 2 / (Math.abs(dy) / len || 1e-6));
    const s = t(NODE_W, NODE_H) / len, a = 1 - (t(NODE_W, NODE_H) + 6) / len;
    const sx = x1 + dx * s, sy = y1 + dy * s, ex = x1 + dx * a, ey = y1 + dy * a;
    const bend = e.conditional ? 24 : 0, mx = (sx + ex) / 2 - (dy / len) * bend, my = (sy + ey) / 2 + (dx / len) * bend;
    return `<path class="edge ${e.conditional ? "conditional" : ""}" d="M${sx},${sy} Q${mx},${my} ${ex},${ey}" marker-end="url(#arrow)"/>`;
  };
  const node = (n) => {
    const [x, y] = LAYOUT[n.id]; const cls = ["node", n.gate ? "gate" : "", visited.has(n.id) ? "visited" : "", current === n.id ? "current" : ""].join(" ");
    const label = n.id.replace(/__/g, "").replace("_", " ").toUpperCase() === "START" ? "START" : n.id.replace(/__/g, "").replace("_", " ");
    return `<g class="${cls}"><rect x="${x - NODE_W / 2}" y="${y - NODE_H / 2}" width="${NODE_W}" height="${NODE_H}"/><text x="${x}" y="${y}">${esc(label === "end" ? "END" : label)}</text></g>`;
  };
  $("#graph").innerHTML = `<svg viewBox="0 0 840 410" role="img" aria-label="Agent graph">
    <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker></defs>
    ${g.edges.filter((e) => LAYOUT[e.from] && LAYOUT[e.to]).map(edge).join("")}${g.nodes.filter((n) => LAYOUT[n.id]).map(node).join("")}</svg>
    <p class="hint">Dashed arrows are decisions made by code at run time (for example, strategy chooses between searching again and finalizing). Solid arrows always happen.</p>`;
}

// ───────────────────────────── DOCS & DECISIONS ─────────────────────────────
const DOC_LIST = [["solution", "Solution explained"], ["talking_points", "Talking points"], ["engineering_note", "Engineering note"], ["appendix", "Failures, rubric, calibration"], ["readme", "README"]];
let currentDoc = "engineering_note";

async function loadDoc(name, target) {
  const doc = await api(`/content/${name}`);
  $(target).innerHTML = markdown(doc.markdown);
}
function buildDocButtons() {
  $("#doc-buttons").innerHTML = DOC_LIST.map(([id, label]) => `<button data-doc="${id}" class="${id === currentDoc ? "primary" : ""}">${esc(label)}</button>`).join("");
  $("#doc-buttons").onclick = (e) => { const id = e.target.dataset.doc; if (id) { currentDoc = id; buildDocButtons(); loadDoc(id, "#doc-body"); } };
}

// ───────────────────────────── EVALUATION tab ─────────────────────────────
function compareRows(rows) { // [{label, value, max, text, kind}]
  return rows.map((r) => `<div class="compare"><span>${esc(r.label)}</span><div class="bar ${r.kind || ""}"><i style="width:${Math.max(1, (r.value / r.max) * 100)}%"></i></div><b>${esc(r.text)}</b></div>`).join("");
}

async function loadEvaluation() {
  const el = $("#eval-body");
  let e;
  try { e = await api("/eval"); } catch (err) { el.innerHTML = `<p>No results yet.</p><button class="primary" onclick="runEval()">Run evaluation</button>`; return; }
  const H = e.quality.heldout, st = e.stress, c = e.cost, l = e.latency, m = e.meta;
  el.innerHTML = `<h2>Evaluation</h2>
    <div class="callout warn"><b>Read this first.</b> Labels: ${esc(m.labels_reviewed)} reviewed, by an AI reviewer using the same rubric as the rules (not an independent human). Rule-like systems therefore score about 100% on them by construction. The stress cases (hand-written, truth not from the rules), the cost projection and the latency are the trustworthy parts. No live LLM was run.</div>
    <div class="stats">
      <div class="stat"><b>${pct(st.test2.classifier.acc)}</b><span>classifier accuracy on unseen stress cases (rules ${pct(st.test2.rules.acc)}, keyword ${pct(st.test2.baseline_literal.acc)})</span></div>
      <div class="stat"><b>${st.test2.classifier.false_met} vs ${st.test2.rules.false_met}</b><span>false "met" on stress cases, classifier vs rules (n=${st.test2.n})</span></div>
      <div class="stat"><b>${pct(c.cost_reduction, 1)}</b><span>projected cost reduction vs an LLM that reads every candidate (${c.baseline_calls} → ${c.improved_calls} calls)</span></div>
      <div class="stat"><b>${l.improved.median_ms} ms</b><span>median compute per search-assess-score pass (P95 ${l.improved.p95_ms} ms, ${l.improved.samples} runs)</span></div>
    </div>
    <h3>Must-have verdict accuracy on held-out labels</h3>
    ${compareRows([{ label: "Keyword baseline", value: H.baseline.skill_verdict_acc, max: 1, text: pct(H.baseline.skill_verdict_acc), kind: "bad" },
                   { label: "Improved (classifier gate)", value: H.improved.skill_verdict_acc, max: 1, text: pct(H.improved.skill_verdict_acc), kind: "good" }])}
    <p class="hint">False "met" on held-out: baseline ${H.baseline.false_met}, improved ${H.improved.false_met}. Constraint violations in top-5 shortlists: baseline ${H.baseline.constraint_violations}, improved ${H.improved.constraint_violations}. Quotes verbatim in profile: ${esc(H.improved.quote_grounded)}.</p>
    <h3>Independent stress cases (accuracy)</h3>
    ${["test1", "test2"].map((s) => `<p class="hint" style="margin-bottom:0">${s} (n=${st[s].n}${s === "test1" ? ", seen while debugging" : ", never inspected"})</p>` + compareRows([
      { label: "Keyword baseline", value: st[s].baseline_literal.acc, max: 1, text: pct(st[s].baseline_literal.acc), kind: "bad" },
      { label: "Rule assessor", value: st[s].rules.acc, max: 1, text: pct(st[s].rules.acc), kind: "bad" },
      { label: "Trained classifier", value: st[s].classifier.acc, max: 1, text: pct(st[s].classifier.acc), kind: "good" }])).join("")}
    <h3>Cost and tokens (5 briefs, 50 candidates each, assumed prices)</h3>
    ${compareRows([{ label: "LLM reads every candidate", value: c.baseline_tokens_in + c.baseline_tokens_out, max: c.baseline_tokens_in + c.baseline_tokens_out, text: `${(c.baseline_tokens_in + c.baseline_tokens_out).toLocaleString()} tok`, kind: "bad" },
                   { label: "Improved (top-15 evidence)", value: c.improved_tokens_in + c.improved_tokens_out, max: c.baseline_tokens_in + c.baseline_tokens_out, text: `${(c.improved_tokens_in + c.improved_tokens_out).toLocaleString()} tok`, kind: "good" }])}
    <p class="hint">Projection from real prompt sizes (chars/4), not a measured LLM run. The improved pipeline is slower on CPU than the keyword baseline (${l.improved.median_ms} ms vs ${l.baseline_gate.median_ms} ms); the point is correctness and cost.</p>
    <h3>Retrieval recall@50 and brief parsing</h3>
    <table><tr><th>System</th><th>Recall vs whole corpus</th><th>Recall of labelled-relevant</th></tr>
      ${Object.entries(e.retrieval).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${fmt(v["R@50_silver"])}</td><td>${fmt(v["R@50_labelled_relevant"])}</td></tr>`).join("")}</table>
    <table><tr><th>Brief</th><th>Parsed exactly</th><th>Clarifying questions</th></tr>
      ${Object.entries(e.parse).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.exact ? chip("yes", "ok") : chip("no", "warn")}</td><td>${v.clarifying_questions}</td></tr>`).join("")}</table>
    <p class="hint">Run conditions: ${m.latency_runs} latency runs × 5 briefs, ${m.cpu_count} CPU cores, Python ${esc(m.python)}, retriever ${esc(m.retriever)}, as-of ${esc(m.asof)}, offline.</p>
    <div class="row"><button class="primary" onclick="runEval()">Re-run evaluation (about a minute)</button><span id="eval-status" class="hint"></span><button onclick="loadDoc('eval_report', '#eval-full')">Show full report</button></div>
    <div class="doc" id="eval-full"></div>`;
}
window.loadDoc = loadDoc;
window.runEval = async () => {
  try { await api("/eval/run", { method: "POST" }); } catch (e) { /* already running is fine */ }
  const poll = async () => {
    const s = await api("/eval/status");
    const label = $("#eval-status"); if (label) label.textContent = s.running ? "running..." : s.ok === false ? "failed: " + s.log : "";
    if (s.running) setTimeout(poll, 2000); else if (s.ok) loadEvaluation();
  };
  poll();
};

// ───────────────────────────── boot ─────────────────────────────
async function boot() {
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $("#start-btn").addEventListener("click", startSession);
  $("#reset-btn").addEventListener("click", resetSession);
  $("#results").addEventListener("click", onCandidateAction);
  const briefs = await api("/briefs");
  $("#brief-select").innerHTML = briefs.map((b, i) => `<option value="${i}">${esc(b.id)}: ${esc(b.kind.replace(/_/g, " "))}</option>`).join("");
  const pick = () => { $("#brief-text").value = briefs[$("#brief-select").value].text; };
  $("#brief-select").addEventListener("change", pick); pick();
  buildDocButtons(); renderStepper(); loadSteps();
  $("#data-body").addEventListener("click", onDataEvent);
  $("#data-body").addEventListener("change", onDataEvent);
  $("#data-body").addEventListener("input", (e) => {   // search box: re-render the profile table but keep focus
    if (e.target.id !== "data-q") return;
    DATA.filter = e.target.value; renderData();
    const q = $("#data-q"); q.focus(); q.setSelectionRange(q.value.length, q.value.length);
  });
  const health = await api("/healthz").catch(() => ({}));
  $("#status-badges").innerHTML = chip(health.llm ? "LLM: live" : "LLM: offline (rules + policy)", health.llm ? "ok" : "info") + chip(`tools: ${esc(health.tools || "local")}`, "info");
}
boot();
