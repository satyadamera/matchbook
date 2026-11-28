// matchbook front end: no framework, just the DOM.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const view = $("#view");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (v) => (v == null ? "—" : (v < 0 ? "−$" : "$") + Math.abs(Number(v)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const moneyK = (v) => {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return "$" + (v / 1e6).toFixed(2) + "M";
  if (a >= 1e4) return "$" + (v / 1e3).toFixed(1) + "k";
  return money(v);
};
const pct = (v, d = 0) => (v == null ? "—" : (v * 100).toFixed(d) + "%");
const secs = (ms) => (ms == null ? "—" : (ms / 1000).toFixed(1) + "s");

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || r.statusText);
  return body;
}

const STATE_LABEL = { approved: "Approved", on_hold: "On hold", rejected: "Rejected", running: "Running", error: "Error" };
const CODE_LABEL = {
  OVER_PO_BALANCE: "Over PO balance", LINE_NOT_ON_PO: "Line not on PO", DUPLICATE: "Duplicate invoice",
  PROBABLE_DUPLICATE: "Probable duplicate", PO_INFERRED: "No PO quoted", PO_MISSING: "No PO found",
  BANK_MISMATCH: "Bank details changed", MATH_TOTAL: "Total doesn't add up", MATH_LINES: "Lines ≠ subtotal",
  MATH_LINE_EXT: "Line maths wrong", LOW_CONFIDENCE: "Low read confidence", VENDOR_UNKNOWN: "Unknown vendor",
  VENDOR_INACTIVE: "Inactive vendor", FIELD_MISSING_NUMBER: "No invoice number", FIELD_MISSING_TOTAL: "No total",
  FIELD_MISSING_DATE: "No invoice date", PO_NOT_FOUND: "PO not found", PO_WRONG_VENDOR: "PO of another vendor",
  PO_CLOSED: "PO closed", LINE_PRICE: "Price above PO", LINE_QTY: "Qty above PO", TAX_RATE_HIGH: "Tax rate high",
  POOR_SCAN: "Poor-quality scan", CREDIT_NOTE: "Credit note", DATE_FUTURE: "Future-dated", DATE_STALE: "Stale invoice", CURRENCY: "Currency mismatch", WITHIN_TOLERANCE: "In tolerance",
};

const G = {
  pass: `<svg class="glyph" viewBox="0 0 16 16"><circle cx="8" cy="8" r="7.5" fill="var(--ok)"/><path d="M4.6 8.3l2.2 2.2 4.6-4.8" fill="none" stroke="var(--on-status)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  warn: `<svg class="glyph" viewBox="0 0 16 16"><circle cx="8" cy="8" r="7.5" fill="var(--hold)"/><path d="M8 4.2v4.6" stroke="var(--on-status)" stroke-width="1.8" stroke-linecap="round"/><circle cx="8" cy="11.4" r="1.05" fill="var(--on-status)"/></svg>`,
  hold: `<svg class="glyph" viewBox="0 0 16 16"><circle cx="8" cy="8" r="7.5" fill="var(--hold)"/><path d="M6.3 5v6M9.7 5v6" stroke="var(--on-status)" stroke-width="1.8" stroke-linecap="round"/></svg>`,
  fail: `<svg class="glyph" viewBox="0 0 16 16"><circle cx="8" cy="8" r="7.5" fill="var(--bad)"/><path d="M5.5 5.5l5 5M10.5 5.5l-5 5" stroke="var(--on-status)" stroke-width="1.7" stroke-linecap="round"/></svg>`,
  info: `<svg class="glyph" viewBox="0 0 16 16"><circle cx="8" cy="8" r="7" fill="none" stroke="var(--ink-3)" stroke-width="1.2"/><circle cx="8" cy="5" r="1" fill="var(--ink-3)"/><path d="M8 7.3v4" stroke="var(--ink-3)" stroke-width="1.6" stroke-linecap="round"/></svg>`,
};
G.reject = G.fail;
const sevGlyph = (s) => ({ reject: G.fail, hold: G.hold, warn: G.warn, info: G.info }[s] || G.info);
const chip = (state, extra = "") =>
  `<span class="chip ${state}">${{ approved: "●", on_hold: "‖", rejected: "✕", running: "◌", error: "!" }[state] || ""} ${STATE_LABEL[state] || state}${extra}</span>`;

let META = null;
let ENGINE = localStorage.getItem("mb.engine") || "";
const engineInfo = (id) => (META.engines || []).find((e) => e.id === id);
const usableEngines = () => (META.engines || []).filter((e) => e.available);

function updatePill() {
  const pill = $("#engine-pill");
  const e = engineInfo(ENGINE) || engineInfo("local");
  const model = e.id !== "local";
  pill.classList.toggle("on", model);
  $("span", pill).textContent = model ? `${e.label} · ${e.model.replace("claude-", "")}` : "Local parser + OCR";
  pill.title = model ? `Extraction by ${e.model}${e.effort ? ` (effort ${e.effort})` : ""}; rules decide`
    : "Extraction runs locally (text layer or OCR); rules decide";
}
let current = { id: null, es: null, clock: null };

// ---------------------------------------------------------------- boot & routing
async function boot() {
  META = await api("/api/meta");
  if (!usableEngines().some((e) => e.id === ENGINE)) ENGINE = META.default_engine;
  updatePill();
  $("#bizdate").textContent = new Date(META.business_date + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  $("#theme-btn").onclick = () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("mb.theme", next);
  };
  // follow the OS setting until the user picks a theme themselves
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
    if (!localStorage.getItem("mb.theme")) document.documentElement.dataset.theme = e.matches ? "dark" : "light";
  });
  $("#reset-btn").onclick = async () => {
    if (!confirm("Reset demo data?\n\nClears every run and restores the seed ledger and POs.")) return;
    await api("/api/reset", { method: "POST" });
    location.hash = "#/";
    route();
    refreshBadge();
  };
  window.addEventListener("hashchange", route);
  route();
  refreshBadge();
}

function route() {
  const h = location.hash.replace(/^#/, "") || "/";
  const page = h.startsWith("/run/") || h === "/" ? "process" : h.slice(1);
  $$("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === page));
  if (!(h.startsWith("/run/") && current.id === h.slice(5))) closeRun();
  if (h === "/") return renderProcess(null);
  if (h.startsWith("/run/")) return renderProcess(h.slice(5));
  if (h === "/ledger") return renderLedger();
  if (h === "/records") return renderRecords();
  if (h === "/policy") return renderPolicy();
  location.hash = "#/";
}

async function refreshBadge() {
  try {
    const s = await api("/api/stats");
    const b = $("#review-badge");
    b.hidden = !s.needs_review;
    b.textContent = s.needs_review;
    b.title = `${s.needs_review} invoice(s) waiting on a person`;
  } catch (_) { /* non-critical */ }
}

// ---------------------------------------------------------------- process view
function inboxHTML() {
  const slips = META.samples.map((s) => {
    const kind = s.id === "happy" ? "happy" : s.tag.startsWith("Edge") ? "edge" : "";
    return `<button class="slip" data-sample="${s.id}" data-file="${esc(s.file)}">
      <span class="tag ${kind}">${esc(s.tag)}</span>
      <span class="title">${esc(s.title)}</span>
      <span class="story">${esc(s.story)}</span>
      <span class="go">→</span></button>`;
  }).join("");
  return `
    <div class="eyebrow"><b>01</b> — Drop an invoice</div>
    <label class="drop" id="drop">
      <input type="file" id="file" accept="application/pdf,image/png,image/jpeg">
      <div><div class="big">Drop a PDF here</div><div class="small">or click to browse · PDF, PNG, JPG · 15 MB</div></div>
    </label>
    <div class="engine-row">
      <span class="eyebrow">Read with</span>
      <div class="seg" role="group" aria-label="Extraction engine">
        ${usableEngines().map((e) => `<button data-engine="${e.id}" title="${esc(e.id === "local" ? "pdf text layer, or OCR for scans" : e.model)}">${esc(e.label)}</button>`).join("")}
      </div>
    </div>
    <div class="eyebrow"><b>02</b> — Or run a prepared case</div>
    <div class="slips">${slips}</div>`;
}

function bindInbox() {
  const setEngine = (e) => {
    ENGINE = e;
    localStorage.setItem("mb.engine", e);
    $$("[data-engine]").forEach((b) => b.classList.toggle("on", b.dataset.engine === e));
    updatePill();
  };
  setEngine(ENGINE);
  $$("[data-engine]").forEach((b) => (b.onclick = () => setEngine(b.dataset.engine)));
  $$(".slip").forEach((b) => (b.onclick = () => startRun({ sample_id: b.dataset.sample })));
  const drop = $("#drop");
  const file = $("#file");
  file.onchange = () => file.files[0] && startRun({ file: file.files[0] });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && startRun({ file: e.dataTransfer.files[0] }));
}

async function startRun({ sample_id, file }) {
  const fd = new FormData();
  if (sample_id) fd.append("sample_id", sample_id);
  if (file) fd.append("file", file);
  fd.append("engine", ENGINE);
  try {
    const { run_id } = await api("/api/runs", { method: "POST", body: fd });
    location.hash = `#/run/${run_id}`;
  } catch (e) {
    alert("Couldn't start the run: " + e.message);
  }
}

function renderProcess(runId) {
  if (!$(".process", view)) {
    view.innerHTML = `<div class="process">
      <section class="inbox" aria-label="Inbox">${inboxHTML()}</section>
      <section class="tape" id="tape" aria-live="polite"></section>
      <section class="verdict" id="verdict"></section></div>`;
    bindInbox();
  }
  if (!runId) {
    $$(".slip").forEach((s) => s.classList.remove("active"));
    $("#tape").innerHTML = heroHTML();
    $("#verdict").innerHTML = `<div class="vbody"><div class="waiting"><div class="ghost-stamp">VERDICT</div>
      <div>The decision lands here, with every reason<br>traced to a rule and a number.</div></div></div>`;
    return;
  }
  if (current.id !== runId) openRun(runId);
}

function heroHTML() {
  const ai = new Set(["extract"]);
  return `<div class="hero">
    <div class="eyebrow">PS-1 · Invoice to decision</div>
    <h1>Every invoice, matched<br>and <em>explained</em>.</h1>
    <p>Drop a vendor invoice or run one of the prepared cases. Watch it go through seven stages, then get a decision
       you can defend: approve, hold for a named person, or reject with a note to the vendor.</p>
    <ol class="flow">${META.stages.map((s, i) => `<li class="${ai.has(s.id) ? "ai" : ""}"><span class="n">0${i + 1}</span>
      <span class="nm">${esc(s.name)}</span><span class="bl">${esc(s.blurb)}</span></li>`).join("")}</ol>
    <div class="principle">${G.info}<div><b>The model reads; rules decide.</b> The model only transcribes the page.
      Matching, tolerances, duplicate checks and the final call are deterministic code, so every outcome is reproducible and auditable.</div></div>
  </div>`;
}

function closeRun() {
  if (current.es) current.es.close();
  if (current.clock) clearInterval(current.clock);
  current = { id: null, es: null, clock: null };
}

async function openRun(id) {
  closeRun();
  current.id = id;
  let run;
  try {
    run = await api(`/api/runs/${id}`);
  } catch (e) {
    $("#tape").innerHTML = `<div class="hero"><h1>Run not found</h1><p>${esc(e.message)}</p></div>`;
    return;
  }
  if (current.id !== id) return;
  const live = run.status === "running";
  current.run = run;
  current.live = live;
  current.events = [];
  $$(".slip").forEach((s) => s.classList.toggle("active", s.dataset.file === run.filename));

  $("#tape").innerHTML = `
    <div class="tape-head">
      <span class="runno">RUN #${String(run.seq).padStart(4, "0")}</span>
      <span class="file" title="${esc(run.filename)}">${esc(run.label ? run.label + " · " : "")}${esc(run.filename)}</span>
      <span class="clock ${live ? "live" : ""}" id="clock">${live ? "0.0s" : secs(run.duration_ms)}</span>
    </div>
    <ol class="stages">${META.stages.map((s, i) => `
      <li class="stage pending" id="st-${s.id}">
        <span class="n">0${i + 1}</span>
        <div class="row"><span class="name">${esc(s.name)}</span><span class="blurb">${esc(s.blurb)}</span>
          <span class="leader"></span><span class="ms"></span><span class="status"></span></div>
        <div class="summary"></div><div class="logs"></div><div class="detail"></div>
      </li>`).join("")}</ol>`;

  renderVerdictShell(run, live);
  if (live) {
    const t0 = Date.now() - 50;
    current.clock = setInterval(() => { const c = $("#clock"); if (c) c.textContent = ((Date.now() - t0) / 1000).toFixed(1) + "s"; }, 100);
  }
  const es = new EventSource(`/api/runs/${id}/events`);
  current.es = es;
  es.onmessage = (m) => {
    if (current.id !== id) return es.close();
    onEvent(JSON.parse(m.data));
  };
  es.onerror = () => es.close();
}

function onEvent(ev) {
  current.events.push(ev);
  const live = current.live;
  if (ev.type === "stage") {
    const el = $(`#st-${ev.stage}`);
    if (!el) return;
    if (ev.state === "running") {
      el.className = "stage running";
      $(".status", el).innerHTML = `<span class="spinner"></span>`;
      if (live) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } else {
      el.className = "stage done";
      $(".status", el).innerHTML = { pass: G.pass, warn: G.warn, hold: G.hold, fail: G.fail }[ev.status] || G.info;
      $(".ms", el).textContent = ev.ms < 1000 ? `${ev.ms}ms` : secs(ev.ms);
      $(".summary", el).textContent = ev.summary || "";
      renderStageDetail(el, ev);
      if (ev.stage === "extract" && ev.data?.fields) renderFieldsPane(ev.data.fields);
    }
  } else if (ev.type === "log") {
    const el = $(`#st-${ev.stage} .logs`);
    if (el) { const d = document.createElement("div"); d.textContent = ev.text; el.appendChild(d); }
  } else if (ev.type === "decision") {
    current.decision = ev;
    renderDecision(ev, live);
    if (live) refreshBadge();
  } else if (ev.type === "error") {
    $("#tape .stages").insertAdjacentHTML("beforeend", `<li class="stage done"><span class="n">!!</span>
      <div class="row"><span class="name" style="color:var(--bad)">Process error</span></div>
      <div class="summary">${esc(ev.message)}. The invoice is routed to manual review; nothing was paid.</div></li>`);
    $("#vpane-decision").innerHTML = `<div class="stamp-wrap"><div class="stamp on_hold">On hold<small>PROCESS ERROR</small></div></div>
      <div class="verdict-headline">Couldn't finish processing</div><p class="empty-note">${esc(ev.message)}</p>`;
    showTab("decision");
  } else if (ev.type === "end") {
    if (current.clock) { clearInterval(current.clock); current.clock = null; }
    const c = $("#clock");
    if (c) { c.classList.remove("live"); c.textContent = secs(ev.t); }
    current.es?.close();
  }
}

// ---------------------------------------------------------------- stage detail renderers
function checksHTML(checks) {
  if (!checks?.length) return "";
  return `<ul class="checks">${checks.map((c) => `<li>${G[c.result] || G.info}<span><b>${esc(c.label)}</b>${c.detail ? ` <em>${esc(c.detail)}</em>` : ""}</span></li>`).join("")}</ul>`;
}

function renderStageDetail(el, ev) {
  const logs = $(".logs", el);
  const detail = $(".detail", el);
  const rulesStage = ["validate", "vendor", "po_match", "duplicate"].includes(ev.stage);
  if (rulesStage) logs.innerHTML = ""; // the drip-fed log lines become a proper checklist
  let html = rulesStage ? checksHTML(ev.checks) : "";
  if (ev.stage === "extract" && ev.data?.fields) html += extractExhibit(ev.data.fields);
  if (ev.stage === "vendor" && ev.data?.bank) html += bankExhibit(ev.data.bank);
  if (ev.stage === "po_match") html += poExhibit(ev.data || {});
  if (ev.stage === "duplicate" && ev.data?.match) html += dupExhibit(ev.data.match);
  detail.innerHTML = html;
}

function confHTML(c) {
  if (c == null) return "";
  const low = c < 0.75;
  return `<span class="conf ${low ? "low" : ""}" title="read confidence">${Math.round(c * 100)}%<i><b style="width:${Math.round(c * 100)}%"></b></i></span>`;
}

function extractExhibit(f) {
  const c = f.confidence || {};
  const row = (k, v, conf) => `<tr><td>${k}</td><td class="v ${v == null || v === "" ? "missing" : ""}">${v == null || v === "" ? "not on document" : esc(v)}${confHTML(v == null || v === "" ? null : conf)}</td></tr>`;
  const tax = f.tax_amount == null ? null : money(f.tax_amount) + (f.tax_rate_percent ? ` (${f.tax_rate_percent}%)` : "");
  const acct = f.remit_account_number ? `${f.remit_bank_name || "bank"} ••••${f.remit_account_number.slice(-4)}` : null;
  const lines = (f.line_items || []).map((li) => `<tr><td>${esc(li.sku ? li.sku + " · " : "")}${esc(li.description)}</td>
      <td class="r num">${li.quantity ?? "—"}</td><td class="r num">${li.unit_price == null ? "—" : li.unit_price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}</td>
      <td class="r num">${money(li.amount)}</td></tr>`).join("");
  return `<div class="exhibit"><h4>Extracted fields</h4><table class="kv">
    ${row("Vendor", f.vendor_name, c.vendor_name)}
    ${row("Invoice #", f.invoice_number, c.invoice_number)}
    ${row("Invoice date", f.invoice_date, c.invoice_date)}
    ${row("PO reference", f.po_reference_raw || f.po_reference, c.po_reference)}
    ${row("Subtotal", f.subtotal == null ? null : money(f.subtotal))}
    ${row("Tax", tax)}
    ${row("Total due", f.total == null ? null : money(f.total), c.total)}
    ${row("Remit to", acct)}
    </table>
    ${f.payment_instruction_change ? `<ul class="checks" style="margin-top:8px"><li>${G.warn}<span><b>Document announces a change of bank details</b></span></li></ul>` : ""}
    ${lines ? `<table class="mini" style="margin-top:12px"><tr><th>Line</th><th class="r">Qty</th><th class="r">Unit</th><th class="r">Amount</th></tr>${lines}</table>` : ""}
  </div>`;
}

function bankExhibit(b) {
  const cell = (a, m) => `<td class="mono ${a === m ? "same" : "diff"}">${esc(a ?? "—")}</td>`;
  return `<div class="exhibit"><h4>Remit-to vs vendor master</h4><table class="mini">
    <tr><th></th><th>On invoice</th><th>Vendor master</th></tr>
    <tr><td>Bank</td>${cell(b.invoice.bank, b.master.bank)}<td class="mono">${esc(b.master.bank)}</td></tr>
    <tr><td>Account</td>${cell(b.invoice.account, b.master.account)}<td class="mono">${esc(b.master.account)}</td></tr>
    <tr><td>Routing</td>${cell(b.invoice.routing, b.master.routing)}<td class="mono">${esc(b.master.routing)}</td></tr>
  </table></div>`;
}

function poExhibit(d) {
  let html = "";
  if (d.candidates?.length) {
    html += `<div class="exhibit"><h4>PO candidates (no PO quoted)</h4><table class="mini">
      <tr><th>PO</th><th>Description</th><th class="r">Open</th><th>Score</th></tr>
      ${d.candidates.map((c, i) => `<tr><td class="mono">${esc(c.po_number)}</td><td>${esc(c.description)}</td>
        <td class="r num">${money(c.open_balance)}</td>
        <td class="mono" data-tip="description ${pct(c.parts.description)} · amount fit ${pct(c.parts.amount_fit)} · date ${pct(c.parts.date)}">
        <span class="scorebar ${i === 0 ? "top" : ""}"><b style="width:${Math.min(100, c.score * 100)}%"></b></span>${c.score.toFixed(2)}</td></tr>`).join("")}
      </table></div>`;
  }
  const p = d.po;
  if (p) {
    const A = p.amount, B = p.billed, T = p.this_invoice;
    const E = Math.max(A, B + T);
    const within = Math.max(0, Math.min(T, A - B));
    const over = Math.max(0, B + T - A);
    const rem = Math.max(0, A - B - T);
    const tolOk = over > 0 && p.variance <= p.allowed_variance;
    const w = (v) => `${(v / E) * 100}%`;
    html += `<div class="exhibit"><h4>${esc(p.po_number)}${p.inferred ? " (inferred)" : ""} · cumulative billing</h4>
      <div class="pobar">
        <div class="track">
          ${B ? `<div class="seg-b" style="width:${w(B)}" data-tip="Billed before: ${money(B)}"></div>` : ""}
          ${within ? `<div class="seg-t" style="width:${w(within)}" data-tip="This invoice within PO: ${money(within)}"></div>` : ""}
          ${over ? `<div class="seg-o" style="width:${w(over)};${tolOk ? "background:var(--hold)" : ""}" data-tip="Over PO: ${money(over)}${tolOk ? " (inside tolerance)" : ""}"></div>` : ""}
          ${rem ? `<div class="seg-r" style="width:${w(rem)}" data-tip="Left on PO after this: ${money(rem)}"></div>` : ""}
          <div class="cap" style="left:${(A / E) * 100}%"><span>PO ${moneyK(A)}</span></div>
        </div>
        <div class="legend">
          <span><i style="background:var(--ink)"></i>Billed before ${money(B)}</span>
          <span><i style="background:var(--signal)"></i>This invoice ${money(T)}</span>
          ${over ? `<span><i style="background:${tolOk ? "var(--hold)" : "var(--bad)"}"></i>Over by ${money(over)}</span>` : `<span><i style="background:var(--paper-2);border:1px dashed var(--rule)"></i>Left after ${money(rem)}</span>`}
        </div>
      </div>
      ${p.prior_invoices?.length ? `<table class="mini" style="margin-top:12px"><tr><th>Earlier invoice</th><th>Date</th><th>Status</th><th class="r">Amount</th></tr>
        ${p.prior_invoices.map((x) => `<tr><td class="mono">${esc(x.invoice_number)}</td><td class="mono">${esc(x.date)}</td><td>${esc(x.status)}</td><td class="r num">${money(x.amount)}</td></tr>`).join("")}</table>` : ""}
    </div>`;
  }
  if (d.lines?.length) {
    html += `<div class="exhibit"><h4>Line match</h4><table class="mini">
      <tr><th>Invoice line</th><th>PO line</th><th class="r">Amount</th><th></th></tr>
      ${d.lines.map((l) => `<tr><td>${esc(l.description)}</td><td class="mono">${l.po_line ? "#" + l.po_line : "—"}</td>
        <td class="r num">${money(l.amount)}</td><td>${l.result === "warn" ? G.warn : l.result === "info" ? G.info : G.pass}
        ${l.note ? `<span class="mono" style="font-size:11px;color:var(--ink-3);margin-left:4px">${esc(l.note)}</span>` : ""}</td></tr>`).join("")}
    </table></div>`;
  }
  return html;
}

function dupExhibit(m) {
  return `<div class="exhibit"><h4>Side by side with the ledger</h4><table class="mini">
    <tr><th></th><th>This invoice</th><th>In ledger</th></tr>
    ${m.field_rows.map(([k, a, b]) => `<tr><td>${esc(k)}</td><td class="mono">${esc(a ?? "—")}</td><td class="mono ${a === b ? "same" : ""}">${esc(b ?? "—")}</td></tr>`).join("")}
  </table></div>`;
}

// ---------------------------------------------------------------- verdict panel
function renderVerdictShell(run, live) {
  $("#verdict").innerHTML = `
    <div class="vtabs" role="tablist">
      <button data-tab="decision">Decision</button><button data-tab="document">Document</button><button data-tab="fields">Fields</button>
    </div>
    <div class="vbody">
      <div class="vpane" id="vpane-decision"><div class="waiting"><div class="ghost-stamp">${live ? "WORKING" : "…"}</div><div>Running the checks…</div></div></div>
      <div class="vpane doc" id="vpane-document" hidden><iframe title="Invoice document" src="/api/runs/${run.id}/document#view=FitH&toolbar=0"></iframe></div>
      <div class="vpane" id="vpane-fields" hidden><p class="empty-note">Fields appear after extraction.</p></div>
    </div>`;
  $$("[data-tab]").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
  showTab(live ? "document" : "decision");
}

function showTab(t) {
  $$("[data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  ["decision", "document", "fields"].forEach((p) => { const el = $(`#vpane-${p}`); if (el) el.hidden = p !== t; });
}

function renderFieldsPane(fields) {
  const json = JSON.stringify(fields, null, 2)
    .replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]))
    .replace(/("(?:[^"\\]|\\.)*")(\s*:)?|\b(-?\d+(?:\.\d+)?)\b|\b(null|true|false)\b/g, (m, s, colon, n, z) =>
      s ? (colon ? `<span class="k">${s}</span>${colon}` : `<span class="s">${s}</span>`) : n ? `<span class="n">${n}</span>` : `<span class="z">${z}</span>`);
  $("#vpane-fields").innerHTML = `<div class="eyebrow" style="margin-bottom:12px">Structured output · ${esc(fields.engine || "")}</div><pre class="json">${json}</pre>`;
}

function renderDecision(out, animate) {
  const run = current.run;
  const reasons = out.reasons || [];
  const subline = { approved: out.pay_on ? "PAY " + new Date(out.pay_on + "T12:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }).toUpperCase() : "AUTO", on_hold: "NEEDS A PERSON", rejected: "RETURN TO VENDOR" }[out.decision];
  const fig2 = out.decision === "approved"
    ? ["Pay on", out.pay_on ? new Date(out.pay_on + "T12:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "—"]
    : out.decision === "on_hold" ? ["Approvable now", money(out.approvable)] : ["Payable", money(0)];
  const vm = out.vendor_message;
  $("#vpane-decision").innerHTML = `
    <div class="stamp-wrap"><div class="stamp ${out.decision} ${animate ? "thud" : ""}">${STATE_LABEL[out.decision]}<small>${subline}</small></div></div>
    <div class="verdict-headline">${esc(out.headline)}</div>
    <div class="figures">
      <div><div class="k">Invoice total</div><div class="v">${money(out.amount)}</div></div>
      <div><div class="k">${fig2[0]}</div><div class="v">${fig2[1]}</div></div>
      <div><div class="k">Matched PO</div><div class="v">${esc(out.po_number || "—")}${out.po_inferred ? "<small>inferred, unconfirmed</small>" : ""}</div></div>
    </div>
    <div class="block"><div class="eyebrow">Why</div>
      ${reasons.length ? `<ul class="reasons">${reasons.map((r) => `<li>${sevGlyph(r.severity)}<div><div class="t">${esc(r.title)}</div>
        <div class="d">${esc(r.detail)}</div><span class="code">${esc(r.code)} · ${esc(r.stage)} · ${r.severity === "warn" ? "noted" : r.severity}</span></div></li>`).join("")}</ul>`
        : `<ul class="reasons"><li>${G.pass}<div><div class="t">No exceptions</div><div class="d">Every check passed. Posted for payment with no human touch.</div></div></li></ul>`}
    </div>
    ${out.actions?.length ? `<div class="block"><div class="eyebrow">Who does what next</div><div class="actions-list">
      ${out.actions.map((a) => `<div class="action"><div class="who">${esc(a.owner)}</div><ul>${a.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>`).join("")}</div></div>` : ""}
    ${vm ? `<div class="block"><div class="eyebrow">Draft to vendor <button class="ghost small" id="copy-email">Copy</button></div>
      <div class="email"><div class="subj">${esc(vm.subject)}</div><pre>${esc(vm.body)}</pre></div></div>` : ""}
    <div class="block" id="review-slot"></div>
    <div class="footnote">Decided by rules, not the model · read by ${esc(engineInfo(run.extractor)?.model || run.extractor || "local parser")}
      · ${reasons.length} finding(s) · run ${esc(run.id)}</div>`;
  if (vm) $("#copy-email").onclick = (e) => { navigator.clipboard.writeText(`Subject: ${vm.subject}\n\n${vm.body}`); e.target.textContent = "Copied"; };
  renderReview(out, run.resolution);
  showTab("decision");
}

function renderReview(out, resolution) {
  const slot = $("#review-slot");
  if (!slot) return;
  if (resolution) {
    const part = resolution.approved_amount != null;
    slot.innerHTML = `<div class="resolved ${resolution.action}">${resolution.action === "approved" ? G.pass : G.fail}
      <div><b>${resolution.action === "approved" ? (part ? `Approved ${money(resolution.approved_amount)}` : "Approved") : "Rejected"} by ${esc(resolution.reviewer)}</b>
      ${part ? `<div style="color:var(--ink-2)">${money(resolution.excess)} over the PO recorded as rejected</div>` : ""}
      <div style="color:var(--ink-2)">${esc(resolution.note || "No note")} · ${new Date(resolution.at).toLocaleString()}</div></div></div>`;
    return;
  }
  if (out.decision !== "on_hold") { slot.innerHTML = ""; return; }
  // an overrun is approved only up to what the PO still covers; the excess is rejected
  const partial = out.subtotal != null && out.approvable != null && out.approvable < out.subtotal - 0.005;
  const nothingLeft = partial && out.approvable <= 0.005;
  const approveLabel = partial ? `Approve ${money(out.approvable)} within ${esc(out.po_number || "PO")}`
    : `Approve${out.po_inferred ? ` on ${esc(out.po_number)}` : ""}`;
  const hint = nothingLeft ? `Nothing is left on ${esc(out.po_number)}. Amend the PO before approving, or reject.`
    : partial ? `The ${money(out.subtotal - out.approvable)} over the PO is recorded as rejected; the vendor rebills it once the PO is amended.` : "";
  slot.innerHTML = `<div class="review"><div class="eyebrow">Reviewer decision</div>
    <textarea id="rv-note" placeholder="${out.po_inferred ? `e.g. Confirmed ${out.po_number} with the buyer` : "What did you verify?"}"></textarea>
    <div class="btns">${nothingLeft ? "" : `<button class="btn ok" id="rv-approve">${approveLabel}</button>`}
    <button class="btn bad" id="rv-reject">Reject</button></div>
    ${hint ? `<div style="color:var(--ink-2);font-size:12.5px;margin-top:10px">${hint}</div>` : ""}</div>`;
  const go = async (action) => {
    const note = $("#rv-note").value;
    if (!note.trim()) { $("#rv-note").focus(); $("#rv-note").placeholder = "A note is required for the audit trail"; return; }
    try {
      const res = await api(`/api/runs/${current.id}/resolve`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, note }) });
      current.run.resolution = res;
      renderReview(out, res);
      refreshBadge();
    } catch (e) { alert(e.message); }
  };
  if ($("#rv-approve")) $("#rv-approve").onclick = () => go("approve");
  $("#rv-reject").onclick = () => go("reject");
}

// ---------------------------------------------------------------- ledger (dashboard)
let LEDGER_FILTER = "all";
async function renderLedger() {
  const [s, runs] = await Promise.all([api("/api/stats"), api("/api/runs")]);
  const state = (r) => (r.resolution ? r.resolution.action : r.decision || r.status);
  const total = s.states.approved + s.states.on_hold + s.states.rejected;
  const mix = [["approved", "var(--ok)"], ["on_hold", "var(--hold)"], ["rejected", "var(--bad)"]];
  const maxEx = Math.max(1, ...s.exceptions.map((e) => e.count));
  view.innerHTML = `<div class="page">
    <div class="page-head"><div><div class="eyebrow">Dashboard</div><h1>Ledger</h1>
      <p>Every run, what it decided, and what's waiting on a person. Click any row to replay it stage by stage.</p></div>
      <a class="btn" href="#/">Process an invoice →</a></div>
    <div class="kpis">
      <div class="kpi"><div class="eyebrow">Invoices processed</div><div class="v">${s.runs}</div><div class="s">since last reset</div></div>
      <div class="kpi"><div class="eyebrow">Straight-through</div><div class="v">${pct(s.straight_through_rate)}</div><div class="s">approved, no human touch</div></div>
      <div class="kpi"><div class="eyebrow">Approved</div><div class="v">${moneyK(s.approved_value)}</div><div class="s">${s.states.approved} invoice(s)</div></div>
      <div class="kpi click" id="kpi-hold"><div class="eyebrow">Waiting on a person</div><div class="v">${moneyK(s.held_value)}</div><div class="s">${s.needs_review} on hold →</div></div>
      <div class="kpi"><div class="eyebrow">Avg. time / invoice</div><div class="v">${secs(s.avg_duration_ms)}</div><div class="s">intake to decision</div></div>
    </div>
    <div class="grid2">
      <div class="panel"><h3>Outcome mix</h3><div class="sub">Current state of every invoice, after reviewer decisions</div>
        ${total ? `<div class="mixbar">${mix.filter(([k]) => s.states[k]).map(([k, c]) => `<div style="flex:${s.states[k]};background:${c}" data-tip="${STATE_LABEL[k]}: ${s.states[k]} of ${total} (${pct(s.states[k] / total)})"></div>`).join("")}</div>` : `<div class="mixbar"><div style="flex:1;background:var(--paper-2)"></div></div>`}
        <div class="legend-row">${mix.map(([k, c]) => `<span><i class="sw" style="background:${c}"></i>${STATE_LABEL[k]} <b>${s.states[k]}</b></span>`).join("")}</div>
        ${(() => {
          const waiting = runs.filter((r) => state(r) === "on_hold");
          if (!waiting.length) return "";
          return `<ul class="queue">${waiting.map((r) => {
            const owners = [...new Set((r.findings || []).filter((f) => f.severity === "hold" && f.owner).map((f) => f.owner))];
            return `<li data-run="${r.id}"><span class="who">${esc(owners.join(" · ") || "AP clerk")}</span>
              <span class="what"><b>${esc(r.vendor_name || r.filename)}</b> <span>· ${esc(r.headline || "")}</span></span>
              <span class="amt">${money(r.total)}</span></li>`;
          }).join("")}</ul>`;
        })()}
      </div>
      <div class="panel"><h3>Why invoices stop</h3><div class="sub">Blocking findings by rule, across all runs</div>
        ${s.exceptions.length ? `<div class="hbars">${s.exceptions.slice(0, 7).map((e) => `<div class="hbar" data-tip="${esc(e.code)}: ${e.count} run(s)">
          <span class="lbl">${esc(CODE_LABEL[e.code] || e.code)}</span><span class="bar"><b style="width:${(e.count / maxEx) * 100}%"></b></span><span class="c">${e.count}</span></div>`).join("")}</div>`
          : `<p class="empty-note">No exceptions yet.</p>`}
      </div>
    </div>
    <div class="filters" id="filters">
      ${[["all", "All"], ["on_hold", "Needs review"], ["approved", "Approved"], ["rejected", "Rejected"]].map(([k, l]) => `<button data-f="${k}" class="${LEDGER_FILTER === k ? "on" : ""}">${l}</button>`).join("")}
      <span class="count" id="row-count"></span>
    </div>
    <div id="runs-table"></div></div>`;
  const draw = () => {
    const rows = runs.filter((r) => LEDGER_FILTER === "all" || state(r) === LEDGER_FILTER);
    $("#row-count").textContent = `${rows.length} run(s)`;
    $("#runs-table").innerHTML = rows.length ? `<table class="ledger"><thead><tr>
      <th>#</th><th>When</th><th>Document</th><th>Vendor</th><th>Invoice</th><th class="r">Amount</th><th>PO</th><th>Outcome</th><th>Read by</th><th class="r">Time</th></tr></thead><tbody>
      ${rows.map((r) => `<tr class="link" data-run="${r.id}">
        <td class="mono muted">${String(r.seq).padStart(4, "0")}</td>
        <td class="muted">${ago(r.created_at)}</td>
        <td class="doc"><b>${esc(r.label || "Upload")}</b><span>${esc(r.filename)}</span></td>
        <td>${esc(r.vendor_name || "—")}</td>
        <td class="mono">${esc(r.invoice_number || "—")}</td>
        <td class="r num">${money(r.total)}</td>
        <td class="mono">${esc(r.po_number || "—")}</td>
        <td>${chip(state(r), r.resolution ? " <small>· reviewer</small>" : "")}</td>
        <td class="mono muted">${esc(r.extractor || "—")}</td>
        <td class="r mono muted">${secs(r.duration_ms)}</td></tr>`).join("")}</tbody></table>`
      : `<p class="empty-note">No runs ${LEDGER_FILTER === "all" ? "yet. Process an invoice to see it here." : "in this view."}</p>`;
    $$("tr[data-run]").forEach((tr) => (tr.onclick = () => (location.hash = `#/run/${tr.dataset.run}`)));
  };
  $$("#filters [data-f]").forEach((b) => (b.onclick = () => { LEDGER_FILTER = b.dataset.f; $$("#filters [data-f]").forEach((x) => x.classList.toggle("on", x === b)); draw(); }));
  $("#kpi-hold").onclick = () => $(`#filters [data-f="on_hold"]`).click();
  $$(".queue li").forEach((li) => (li.onclick = () => (location.hash = `#/run/${li.dataset.run}`)));
  draw();
}

function ago(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

// ---------------------------------------------------------------- records
async function renderRecords() {
  const d = await api("/api/records");
  view.innerHTML = `<div class="page">
    <div class="page-head"><div><div class="eyebrow">System of record</div><h1>Records</h1>
      <p>The procurement data the process checks against: purchase orders, the vendor master and the invoice ledger.
         Approvals consume PO balance; held invoices are shown hatched.</p></div></div>
    <div class="section"><h2>Purchase orders</h2><div class="sub">${d.purchase_orders.length} POs · open balance = amount − approved/paid invoices</div>
      <table class="ledger"><thead><tr><th>PO</th><th>Vendor</th><th>Description</th><th>Buyer</th><th class="r">Amount</th><th class="r">Billed</th><th class="r">Open</th><th>Utilisation</th><th>Status</th></tr></thead><tbody>
      ${d.purchase_orders.map((p) => {
        const b = Math.min(1, p.billed / p.amount), h = Math.min(1 - b, p.on_hold / p.amount);
        return `<tr><td class="mono">${esc(p.po_number)}</td><td>${esc(p.vendor_name)}</td><td class="muted">${esc(p.description)}</td><td class="muted">${esc(p.buyer)}</td>
        <td class="r num">${money(p.amount)}</td><td class="r num">${money(p.billed)}</td><td class="r num">${money(p.open_balance)}</td>
        <td><div class="util" data-tip="billed ${money(p.billed)}${p.on_hold ? ` · on hold ${money(p.on_hold)}` : ""}"><div class="track"><div class="b" style="width:${b * 100}%"></div>${h ? `<div class="h" style="width:${h * 100}%"></div>` : ""}</div><span>${pct(p.billed / p.amount)}</span></div></td>
        <td class="mono muted">${esc(p.status)}</td></tr>`;
      }).join("")}</tbody></table></div>
    <div class="section"><h2>Vendor master</h2><div class="sub">Bank details are the only ones payments go to. Changes are verified by call-back, never from an invoice.</div>
      <table class="ledger"><thead><tr><th>ID</th><th>Vendor</th><th>Status</th><th>Bank on file</th><th>Phone on file</th><th>Terms</th></tr></thead><tbody>
      ${d.vendors.map((v) => `<tr><td class="mono">${esc(v.vendor_id)}</td><td>${esc(v.name)}</td>
        <td>${v.status === "active" ? `<span class="chip approved">● Active</span>` : `<span class="chip rejected">✕ ${esc(v.status)}</span>`}</td>
        <td class="mono">${esc(v.bank_name)} ${esc(v.account_masked)}</td><td class="mono muted">${esc(v.phone)}</td><td class="muted">${esc(v.payment_terms)}</td></tr>`).join("")}</tbody></table></div>
    <div class="section"><h2>Invoice ledger</h2><div class="sub">Seeded history plus everything this process has recorded. Duplicate checks run against this.</div>
      <table class="ledger"><thead><tr><th>Vendor</th><th>Invoice</th><th>Date</th><th>PO</th><th class="r">Subtotal</th><th class="r">Total</th><th>Status</th><th>Source</th></tr></thead><tbody>
      ${d.ledger.map((l) => `<tr class="${l.run_id ? "link" : ""}" ${l.run_id ? `data-run="${l.run_id}"` : ""}><td>${esc(l.vendor_name || l.vendor_id)}</td><td class="mono">${esc(l.invoice_number)}</td>
        <td class="mono muted">${esc(l.invoice_date || "—")}</td><td class="mono">${esc(l.po_number || "—")}</td><td class="r num">${money(l.subtotal)}</td><td class="r num">${money(l.total)}</td>
        <td>${chip(l.status === "paid" ? "approved" : l.status, "").replace("Approved", l.status === "paid" ? "Paid" : "Approved")}</td>
        <td class="muted">${l.run_id ? "this process →" : "seed history"}</td></tr>`).join("")}</tbody></table></div>
  </div>`;
  $$("tr[data-run]").forEach((tr) => (tr.onclick = () => (location.hash = `#/run/${tr.dataset.run}`)));
}

// ---------------------------------------------------------------- policy
async function renderPolicy() {
  const d = await api("/api/policy");
  const p = d.policy;
  const stages = ["validate", "vendor", "po_match", "duplicate"];
  const stageName = Object.fromEntries(META.stages.map((s) => [s.id, s.name]));
  const outcome = { reject: "rejected", hold: "on_hold", warn: "approved" };
  view.innerHTML = `<div class="page">
    <div class="page-head"><div><div class="eyebrow">How decisions are made</div><h1>Policy</h1>
      <p>The rules engine is plain code with named rules and explicit numbers. Change a number here (app/config.py) and the behaviour changes, with no prompt tuning involved.</p></div></div>
    <div class="tenets">
      <div><h4>The model reads. Rules decide.</h4><p>The model transcribes the page into a fixed schema and says how sure it is. It never approves anything.</p></div>
      <div><h4>Unsure means a person.</h4><p>Low read confidence, an inferred PO or a changed bank account go to a named owner, never silently through.</p></div>
      <div><h4>Every outcome has a reason code.</h4><p>Each finding names its rule, its stage and the numbers behind it, so the decision can be audited later.</p></div>
    </div>
    <div class="pol-cards">
      <div><div class="eyebrow">Price tolerance</div><div class="v">${pct(p.price_tolerance_pct)} · $${p.price_tolerance_abs}</div><div class="s">over PO open balance or unit price, whichever is lower</div></div>
      <div><div class="eyebrow">Duplicate window</div><div class="v">${p.duplicate_window_days} days</div><div class="s">same vendor + same amount; exact numbers are matched after normalising format</div></div>
      <div><div class="eyebrow">Read confidence</div><div class="v">≥ ${pct(p.min_field_confidence)}</div><div class="s">key fields below this go to a person</div></div>
      <div><div class="eyebrow">Inferred PO</div><div class="v">≥ ${p.inferred_po_min_score.toFixed(2)}</div><div class="s">with a ${p.inferred_po_min_gap} lead; ${p.auto_apply_inferred_po ? "auto-applied" : "a buyer confirms (no PO, no pay)"}</div></div>
    </div>
    ${stages.map((st) => `<div class="section"><h2>${esc(stageName[st])}</h2><table class="ledger" style="margin-top:12px"><thead><tr><th style="width:230px">Rule</th><th style="width:140px">Outcome</th><th>What it means</th></tr></thead><tbody>
      ${d.rules.filter((r) => r.stage === st).map((r) => `<tr><td class="mono">${esc(r.code)}</td><td>${r.outcome === "warn" ? `<span class="chip running">noted</span>` : chip(outcome[r.outcome])}</td><td>${esc(r.description)}</td></tr>`).join("")}
      </tbody></table></div>`).join("")}
  </div>`;
}

// ---------------------------------------------------------------- tooltips
const tip = $("#tooltip");
document.addEventListener("mouseover", (e) => {
  const t = e.target.closest("[data-tip]");
  if (!t) { tip.hidden = true; return; }
  tip.textContent = t.dataset.tip;
  tip.hidden = false;
});
document.addEventListener("mousemove", (e) => {
  if (tip.hidden) return;
  const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px";
  tip.style.top = e.clientY + 16 + "px";
});

boot();
