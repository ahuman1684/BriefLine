// BriefLine web app: no framework, one state object, views re-rendered from state.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt$ = (v) => (v < 0.01 ? `$${(v || 0).toFixed(4)}` : `$${v.toFixed(3)}`);

const STEPS = [
  { id: "inputs", t: "Inputs", s: "Artwork, sheet, email" },
  { id: "understand", t: "Understand", s: "What the system read" },
  { id: "questions", t: "Questions", s: "Fill the gaps" },
  { id: "brief", t: "Revision brief", s: "Approve each change" },
  { id: "apply", t: "Apply & verify", s: "Draft v2 and proof" },
  { id: "launch", t: "Launch check", s: "Ready to print?" },
  { id: "export", t: "Export", s: "Designer pack" },
];
const KIND_COLOR = {
  ingredients: "#2a66d9", allergen: "#cf3b3b", dietary: "#11865a", net_weight: "#b86e00", nfp: "#0e7490",
  marketing_copy: "#7c5cff", claim_badge: "#c026d3", claim_text: "#c026d3", brand_copy: "#94a3b8", barcode: "#17142b",
  logo: "#11865a", storage: "#64748b", producer: "#64748b", nutrition_badges: "#0e7490", hidden_text: "#cf3b3b",
  active_ingredient: "#2a66d9", warning: "#cf3b3b", ndc: "#b86e00", rx_only: "#cf3b3b", lot_exp: "#64748b", origin: "#64748b",
  directions: "#64748b", spec_field: "#b86e00",
};
const ORIGIN_LABEL = { requested: "Requested", knock_on: "Knock-on", ai_suggestion: "AI suggestion" };
const S = {
  st: null, step: "inputs", sel: null, filter: "all", samples: [], sample: null, files: { artwork: null, sheet: null, request: null },
  health: null, chat: {}, vt: {}, signed: {}, editing: false, compare: 55, layer: "after", busy: false, lowerTab: "keep",
  page: "home", mode: "revise", sampleProduct: null, products: [], heroCut: 62, packs: [], samplePack: null, category: "auto",
};
const CATEGORIES = [["auto", "Auto-detect product type"], ["food", "Food & beverage"], ["cosmetics", "Cosmetics & fragrance"],
  ["pharma", "Pharmaceutical"], ["supplements", "Dietary supplements"], ["household", "Household chemicals"], ["general", "General merchandise"]];
const CAT_RULES = { food: "21 CFR 101 · FALCPA · GS1", cosmetics: "21 CFR 701 · MoCRA · GS1", pharma: "21 CFR 201 · NDC · DSCSA · GS1",
  supplements: "21 CFR 101.36 · 101.93 · GS1", household: "FHSA 16 CFR 1500 · FIFRA · GS1",
  general: "Country of origin · CPSC · FCC · GS1 variants" };

// ------------------------------------------------------------------ api
async function api(path, { method = "GET", json, form } = {}) {
  const opts = { method, headers: {} };
  const pass = localStorage.getItem("bl_passcode");
  if (pass) opts.headers["X-Passcode"] = pass;
  if (json) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(json); }
  if (form) opts.body = form;
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `Request failed (${r.status})`);
  return j;
}
function toast(msg, bad = false) {
  const t = document.createElement("div");
  t.className = "toast" + (bad ? " bad" : "");
  t.textContent = msg;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), bad ? 6000 : 3200);
}

// ------------------------------------------------------------------ helpers on state
const art = () => S.st.artwork;
const elById = (id) => art().elements.find((e) => e.id === id);
const rowById = (id) => S.st.rows.find((r) => r.id === id);
function rowRect(r) {
  const res = S.st.report?.apply?.[r.id];
  if (res?.rect && S.layer === "after") return res.rect;
  if (r.apply_params?.bbox) return r.apply_params.bbox;
  const bs = r.element_ids.map(elById).filter(Boolean).map((e) => e.bbox);
  if (!bs.length) return null;
  return [Math.min(...bs.map((b) => b[0])), Math.min(...bs.map((b) => b[1])), Math.max(...bs.map((b) => b[2])), Math.max(...bs.map((b) => b[3]))];
}
const isSheet = (r) => r.apply_mode === "sheet_only";
function filteredRows() {
  const f = S.filter;
  return S.st.rows.filter((r) => f === "all" || (f === "sheet" ? isSheet(r) : !isSheet(r) && r.origin === f));
}

// ------------------------------------------------------------------ viewer
class Viewer {
  constructor(host, o) {
    this.o = Object.assign({ id: "v", mode: "single", height: 620 }, o);
    this.W = art().width; this.H = art().height;
    host.innerHTML = `
      <div class="viewer" style="height:${this.o.height}px">
        <div class="tools">
          <div class="grp"><button data-z="-">−</button><button data-z="fit">Fit</button><button data-z="+">+</button></div>
          ${this.o.tools || ""}
        </div>
        <div class="vp"><div class="stage" style="width:${this.W}px;height:${this.H}px">
          <img class="i1" src="${this.o.src}" width="${this.W}" height="${this.H}" alt="Artwork">
          ${this.o.src2 ? `<img class="i2" src="${this.o.src2}" width="${this.W}" height="${this.H}" alt="Revised artwork">` : ""}
          <svg viewBox="0 0 ${this.W} ${this.H}" width="${this.W}" height="${this.H}"></svg>
        </div></div>
        ${this.o.mode === "compare" ? `<div class="split-handle"><b>⇆</b></div><div class="split-labels"><span class="chip outline">Before</span><span class="chip requested">After</span></div>` : ""}
        ${this.o.legend ? `<div class="legend">${this.o.legend}</div>` : ""}
      </div>`;
    this.el = $(".viewer", host); this.vp = $(".vp", host); this.stage = $(".stage", host); this.svg = $("svg", host);
    this.handle = $(".split-handle", host); this.i2 = $(".i2", host);
    this.t = S.vt[this.o.id] || null;
    this.bind();
    requestAnimationFrame(() => { this.t ? this.apply(false) : this.fit(false); this.updateSplit(); });
  }
  bind() {
    this.el.addEventListener("click", (e) => {
      const z = e.target.closest("[data-z]");
      if (z) { const v = z.dataset.z; v === "fit" ? this.fit() : this.zoomBy(v === "+" ? 1.4 : 1 / 1.4); }
    });
    this.vp.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = this.vp.getBoundingClientRect();
      this.zoomBy(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top, false);
    }, { passive: false });
    let drag = null;
    this.vp.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".pin,.el,[data-row],[data-el]")) return;
      const r = this.vp.getBoundingClientRect();
      const split = this.o.mode === "compare" && Math.abs(e.clientX - r.left - this.splitX()) < 22;
      drag = { x: e.clientX, y: e.clientY, t: { ...this.t }, split };
      this.vp.setPointerCapture(e.pointerId);
      this.vp.classList.add("drag"); this.stage.classList.add("nt");
    });
    this.vp.addEventListener("pointermove", (e) => {
      if (!drag) return;
      if (drag.split) {
        const r = this.vp.getBoundingClientRect();
        S.compare = Math.max(0, Math.min(100, ((e.clientX - r.left - this.t.x) / this.t.s / this.W) * 100));
        this.updateSplit();
        return;
      }
      this.t.x = drag.t.x + (e.clientX - drag.x); this.t.y = drag.t.y + (e.clientY - drag.y);
      this.apply(false);
    });
    const end = () => { drag = null; this.vp.classList.remove("drag"); this.stage.classList.remove("nt"); };
    this.vp.addEventListener("pointerup", end); this.vp.addEventListener("pointercancel", end);
    this.svg.addEventListener("click", (e) => {
      const t = e.target.closest("[data-row],[data-el]");
      if (t && this.o.onPick) this.o.onPick(t.dataset.row || null, t.dataset.el || null);
    });
  }
  splitX() { return this.t.x + (S.compare / 100) * this.W * this.t.s; }
  updateSplit() {
    if (!this.i2 || !this.t) return;
    this.i2.style.clipPath = `inset(0 0 0 ${S.compare}%)`;
    if (this.handle) this.handle.style.left = `${this.splitX()}px`;
  }
  apply(anim = true) {
    this.stage.classList.toggle("nt", !anim);
    this.stage.style.transform = `translate(${this.t.x}px, ${this.t.y}px) scale(${this.t.s})`;
    this.stage.style.setProperty("--inv", (1 / this.t.s).toFixed(4));
    S.vt[this.o.id] = this.t;
    this.updateSplit();
  }
  fit(anim = true) {
    const w = this.vp.clientWidth, h = this.vp.clientHeight;
    const s = Math.min(w / this.W, h / this.H) * 0.95;
    this.t = { s, x: (w - this.W * s) / 2, y: (h - this.H * s) / 2 };
    this.apply(anim);
  }
  zoomBy(k, cx, cy, anim = true) {
    const w = this.vp.clientWidth, h = this.vp.clientHeight;
    cx ??= w / 2; cy ??= h / 2;
    const s = Math.max(0.15, Math.min(12, this.t.s * k));
    const px = (cx - this.t.x) / this.t.s, py = (cy - this.t.y) / this.t.s;
    this.t = { s, x: cx - px * s, y: cy - py * s };
    this.apply(anim);
  }
  zoomTo(b, pad = 0.55, max = this.o.maxZoom || 6) {
    if (!b) return this.fit();
    const w = this.vp.clientWidth, h = this.vp.clientHeight;
    const bw = Math.max(20, b[2] - b[0]), bh = Math.max(20, b[3] - b[1]);
    const s = Math.max(0.3, Math.min(max, Math.min(w / bw, h / bh) * pad));
    this.t = { s, x: w / 2 - ((b[0] + b[2]) / 2) * s, y: h / 2 - ((b[1] + b[3]) / 2) * s };
    this.apply(true);
  }
  overlay(svg) { this.svg.innerHTML = svg; }
}

// ------------------------------------------------------------------ overlays
function panelsSvg() {
  return art().panels.filter((p) => p.row === "main" && !p.name.startsWith("Glue")).map((p) => {
    const [x0, y0, x1, y1] = p.bbox;
    return `<rect class="panel" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/>
      <text class="plabel" x="${x0 + 8}" y="${y0 + 16}">${esc(p.name.replace(" (principal display panel)", " · PDP"))}</text>`;
  }).join("");
}
function elementsSvg() {
  return art().elements.map((e) => {
    const [x0, y0, x1, y1] = e.bbox;
    const c = KIND_COLOR[e.kind] || "#a3a3b8";
    const dash = e.hidden ? `stroke-dasharray="4 2"` : e.kind === "logo" ? `stroke-dasharray="2 2"` : "";
    return `<rect class="el" data-el="${e.id}" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" stroke="${c}" ${dash}><title>${esc(e.id + " · " + e.kind + (e.hidden ? " (hidden)" : "") + "\n" + e.text.slice(0, 120))}</title></rect>`;
  }).join("");
}
const PIN = { requested: "#5b3991", knock_on: "#2a66d9", ai_suggestion: "#b86e00" };
const VCOL = { verified: "#11865a", needs_designer: "#b86e00", failed: "#cf3b3b", marked: "#6e6a85", sheet: "#6e6a85" };
function pinsSvg(rows, colorFn) {
  return rows.map((r) => {
    const b = rowRect(r);
    if (!b) return "";
    const col = colorFn ? colorFn(r) : PIN[r.origin];
    const n = r.id.slice(1);
    return `<g class="pin" data-row="${r.id}"><circle cx="${b[0] - 2}" cy="${b[1] - 2}" r="${n.length > 1 ? 9 : 8}" fill="${col}"/><text x="${b[0] - 2}" y="${b[1] - 2}">${n}</text><title>${esc(r.id + " · " + r.element)}</title></g>`;
  }).join("");
}
const hlSvg = (b) => (b ? `<rect class="hl" x="${b[0] - 2}" y="${b[1] - 2}" width="${b[2] - b[0] + 4}" height="${b[3] - b[1] + 4}" rx="3"/>` : "");
const src = (w, dpi = 144) => `/api/session/${S.st.sid}/render/${w}?dpi=${dpi}&t=${S.st.applied ? "a" : "b"}${S.renderTick || ""}`;

// ------------------------------------------------------------------ chrome
function renderChrome() {
  const st = S.st;
  document.body.classList.toggle("home", S.page === "home");
  if (S.page === "home") {
    $("#project").outerHTML = `<div class="project nav" id="project"><a href="#how">How it works</a><a href="#showcase">Showcase</a>
      <a href="#validation">Validation</a><a href="#benchmark">Benchmark</a><a href="#faq">FAQ</a></div>`;
    $("#verdictPill").innerHTML = st ? `<button class="btn" data-go="${st.mode === "validate" ? "launch" : "understand"}">Open workspace ⟶</button>` : "";
    const demo0 = (S.health?.provider) === "mock";
    $("#providerPill").className = "pill " + (demo0 ? "demo" : "live");
    $("#providerPill").innerHTML = `<i class="dot"></i>${demo0 ? "Demo mode" : "Live AI"}`;
    return;
  }
  if ($("#project").classList.contains("nav")) $("#project").outerHTML = `<div class="project" id="project"></div>`;
  $("#project").innerHTML = st ? `${esc(st.title)} <span>· ${st.mode === "validate" ? "Launch check" : `${(st.changes || []).length} requested changes`}</span>` : `<span>New revision</span>`;
  const h = S.health;
  const label = st?.provider?.label || h?.label || "";
  const demo = (st?.provider?.provider || h?.provider) === "mock";
  $("#providerPill").className = "pill " + (demo ? "demo" : "live");
  $("#providerPill").innerHTML = `<i class="dot"></i>${demo ? "Demo mode · recorded AI responses" : esc(label) + " · live"}`;
  const v = st?.report?.verdict;
  $("#verdictPill").innerHTML = v ? `<span class="chip ${v.status}" style="font-size:12px;padding:4px 10px">${v.status === "blocked" ? "Not ready to print" : v.status === "warnings" ? "Needs sign-off" : "Ready to print"}</span>` : "";
  const revOnly = ["questions", "brief", "apply"];
  const enabled = (id) => id === "inputs" || (st && !(st.mode === "validate" && revOnly.includes(id)) && (["launch", "export"].includes(id) ? st.applied : true));
  const done = (id) => st && !(st.mode === "validate" && revOnly.includes(id)) && ({ inputs: true, understand: true, questions: st.progress.answered >= st.progress.questions && st.progress.questions > 0,
    brief: st.progress.decided === st.progress.rows, apply: st.applied, launch: st.applied && Object.keys(S.signed).length > 0, export: false }[id]);
  const badge = (id) => {
    if (!st) return "";
    if (id === "questions") { const n = st.progress.questions - st.progress.answered; return n ? `<span class="badge">${n}</span>` : ""; }
    if (id === "brief") { const n = st.progress.rows - st.progress.decided; return n ? `<span class="badge">${n}</span>` : ""; }
    return "";
  };
  const tot = st?.llm?.totals;
  $("#rail").innerHTML = `<h6>Workflow</h6>` + STEPS.map((s, i) => `
    <div class="step ${S.step === s.id ? "on" : ""} ${enabled(s.id) ? "" : "off"} ${done(s.id) && S.step !== s.id ? "done" : ""}" data-go="${s.id}">
      <div class="n">${done(s.id) && S.step !== s.id ? "✓" : i + 1}</div>
      <div><div class="t">${s.t}</div><div class="s">${s.s}</div></div>${badge(s.id)}
    </div>`).join("") + `
    <div class="foot">
      <div style="font-weight:700;margin-bottom:2px">AI usage</div>
      <div class="muted tiny">${esc(label || "—")}</div>
      <div class="meter"><span class="muted">Calls</span><b>${tot?.calls ?? 0}</b>
        <span class="muted">Tokens</span><b>${((tot?.input_tokens || 0) + (tot?.output_tokens || 0)).toLocaleString()}</b>
        <span class="muted">${demo ? "Est. cost" : "Cost"}</span><b>${fmt$(tot?.cost_usd || 0)}</b></div>
      <div class="muted tiny" style="margin-top:6px">The LLM proposes; code verifies every quote, id and number.</div>
    </div>`;
}

function go(step) {
  if (step === "inputs" || step === "home") { location.hash = "#/"; setTimeout(() => $("#start")?.scrollIntoView({ behavior: "smooth" }), 60); return; }
  if (!S.st) return;
  if (S.st.mode === "validate" && ["questions", "brief", "apply"].includes(step)) return toast("This step is part of a revision. Start one from the homepage.");
  if (["launch", "export"].includes(step) && !S.st.applied) return toast("Apply the approved changes first.");
  S.step = step; S.editing = false;
  const h = `#/app/${step}`;
  if (location.hash !== h) location.hash = h; else render();
  $("#main").scrollTo({ top: 0 });
}
function route() {
  const m = location.hash.match(/^#\/app\/(\w+)/);
  if (m && S.st) { S.page = "app"; S.step = m[1]; }
  else if (!location.hash.startsWith("#/app")) S.page = "home";
  else { S.page = "home"; history.replaceState(null, "", "#/"); }
}
window.addEventListener("hashchange", () => { const prev = S.page; route(); render(); if (prev !== S.page || S.page === "app") $("#main").scrollTo({ top: 0 }); });
function render() {
  renderChrome();
  if (S.page === "home") return viewHome($("#main"));
  const v = { inputs: viewHome, understand: viewUnderstand, questions: viewQuestions, brief: viewBrief, apply: viewApply, launch: viewLaunch, export: viewExport }[S.step] || viewUnderstand;
  v($("#main"));
}

// ------------------------------------------------------------------ 1. inputs
function viewInputs(m) {
  const sample = S.samples.find((x) => x.id === S.sample) || S.samples[0];
  m.innerHTML = `<div class="view">
    <div class="hero">
      <div class="hero-l">
        <div class="eyebrow">Esko AIForge · Problem 1</div>
        <h1>From a change email to a verified, print-checked revision.</h1>
        <p>BriefLine reads the artwork's vector content, works out everything the email changes on the pack, including what it doesn't mention, asks you only what it can't know, applies the approved changes to the PDF in the pack's own fonts, and checks the result before print.</p>
      </div>
      <div class="pipeline" style="align-self:end">
        <div><b>Read</b>Vector text, layers, dieline panels, hidden text</div>
        <div><b>Reason</b>Rules + LLM find knock-on changes</div>
        <div><b>Ask</b>Only what's missing or conflicting</div>
        <div><b>Apply</b>Typeset into the PDF, byte-precise</div>
        <div><b>Validate</b>Re-read, pixel-diff, FDA & GS1 checks</div>
      </div>
    </div>
    <div class="inputs">
      <label class="drop" for="fArt">
        <span class="tag chip ${S.files.artwork ? "outline" : "requested"}">${S.files.artwork ? "Uploaded" : "Sample"}</span>
        <div class="muted small" style="font-weight:600">Current artwork · PDF</div>
        <div class="thumb" style="background-image:url(assets/sample_thumb.png)${S.files.artwork ? ";filter:grayscale(1) opacity(.35)" : ""}"></div>
        <div class="name">${esc(S.files.artwork?.name || "DancingFish Berry Crunch 480 g · US carton")}</div>
        <input id="fArt" type="file" accept="application/pdf" hidden>
      </label>
      <label class="drop" for="fSheet">
        <span class="tag chip ${S.files.sheet ? "outline" : "requested"}">${S.files.sheet ? "Uploaded" : "Sample"}</span>
        <div class="muted small" style="font-weight:600">Approved content sheet · XLSX (optional)</div>
        <div class="thumb" style="display:grid;place-items:center;font-size:44px;color:#11865a;background:#f1faf5">▦</div>
        <div class="name">${esc(S.files.sheet?.name || "Berry Crunch US content sheet")}</div>
        <input id="fSheet" type="file" accept=".xlsx" hidden>
      </label>
      <div class="card email" style="padding:14px;display:flex;flex-direction:column;gap:8px">
        <div class="row-flex"><div class="muted small" style="font-weight:600">Change request email</div><span class="spacer" style="flex:1"></span>
          <span class="muted tiny">Try a test email:</span></div>
        <div class="samples">${S.samples.map((x) => `<button data-sample="${x.id}" class="${x.id === (sample && sample.id) ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>
        <textarea id="email" class="input" rows="9" spellcheck="false">${esc(S.emailText ?? sample?.text ?? "")}</textarea>
        <div class="row-flex" style="justify-content:space-between;margin-top:4px">
          <span class="muted tiny">Works offline in demo mode. With a key, the same flow runs on DeepSeek or Claude.</span>
          <button class="btn primary big" id="analyse">Analyse the change ⟶</button>
        </div>
      </div>
    </div></div>`;
  $("#fArt").onchange = (e) => { S.files.artwork = e.target.files[0] || null; S.emailText = $("#email").value; render(); };
  $("#fSheet").onchange = (e) => { S.files.sheet = e.target.files[0] || null; S.emailText = $("#email").value; render(); };
  $("#email").oninput = (e) => (S.emailText = e.target.value);
  $$("[data-sample]").forEach((b) => (b.onclick = () => { S.sample = b.dataset.sample; S.emailText = null; render(); }));
  $("#analyse").onclick = analyse;
}

const TIPS = {
  any: ["A single pack-size change can touch the net quantity, servings, the barcode and the carton itself.",
    "GS1 rules: a new net content, colour or size is a new GTIN, even when the design barely changes.",
    "The engine edits only the drawing instructions of approved rows; a pixel diff proves nothing else moved.",
    "Every AI suggestion starts unapproved. Code checks each quote, element id and cell the model returns.",
    "Text hidden under artwork is still in the PDF. BriefLine finds it from the drawing order."],
  food: ["US labels state net quantity in metric and US units, in the bottom 30% of the front panel (21 CFR 101.105).",
    "Ingredients are listed by weight, highest first (21 CFR 101.4). Add one and its position matters.",
    "Nine major allergens must be declared since the FASTER Act added sesame in 2023."],
  cosmetics: ["Since MoCRA (2022), US cosmetics labels need a contact for adverse-event reports.",
    "Cosmetic ingredients go in descending order; those at 1% or less may follow in any order (21 CFR 701.3).",
    "Liquids declare fluid ounces: 50 mL is 1.69 fl oz, often printed as 1.7."],
  pharma: ["A new strength is a new NDC product code; a new pack size is a new package code (21 CFR 207.35).",
    "A US drug UPC usually carries the NDC: 3 + the ten NDC digits + a check digit.",
    "Prescription labels carry “Rx only” (21 CFR 201.100(b)(1))."],
  supplements: ["Supplements carry a Supplement Facts panel (21 CFR 101.36), not Nutrition Facts.",
    "Structure/function claims need the FDA disclaimer (21 CFR 101.93)."],
  household: ["FHSA labels need a signal word (DANGER, WARNING or CAUTION) and “Keep out of reach of children”.",
    "Disinfectant claims (“kills 99.9% of germs”) make it a pesticide: an EPA Reg. No. is required."],
  general: ["Imported goods are marked with their country of origin (19 CFR 134).",
    "Toys with small parts need the choking-hazard warning (16 CFR 1500.19).",
    "Products with button or coin batteries need the Reese’s Law warning (16 CFR 1263)."],
};
const UP_ICON = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V4"/><path d="M7.5 8.5 12 4l4.5 4.5"/><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/></svg>`;
const upRow = (has, what) => `<div class="up"><span class="upi">${UP_ICON}</span><span>${has ? "Replace" : "Upload"} ${what}</span><span class="muted tiny">or drop it here</span></div>`;
const STAGE_ICON = { pending: "", running: "", done: "✓", warn: "!", skipped: "–", error: "✕" };

async function analyse() {
  const email = (S.emailText ?? $("#email")?.value ?? "").trim();
  const mode = S.mode;
  if (mode === "revise" && email.length < 10 && !S.files.request) return toast("Describe the change, or paste the email from your product team.", true);
  const ov = document.createElement("div");
  ov.className = "runscreen";
  ov.innerHTML = `<div class="rs-card">
    <div class="rs-head"><div><div class="kicker">${mode === "validate" ? "Launch check" : "Revision analysis"}</div>
      <h2>${mode === "validate" ? "Checking the artwork" : "Working through the change"}</h2>
      <p class="muted small">Each step does one job: code where code can, one focused AI call where it cannot, and a code check after every AI answer.</p></div>
      <div class="rs-meta"><b id="rsTime">0.0s</b><span id="rsCalls">0 AI calls</span><button class="btn ghost small" id="rsCancel">Cancel</button></div></div>
    <div class="rs-bar"><i id="rsBar"></i></div>
    <div class="rs-grid"><ol class="rs-stages" id="rsStages"><li class="muted small">Uploading…</li></ol>
      <div class="rs-side"><div class="rs-art" id="rsArt"><div class="rs-ph">Reading the artwork…</div><span class="beam"></span></div>
        <div class="rs-feed-h">Live findings</div><div class="rs-feed" id="rsFeed"></div>
        <div class="rs-tip"><span class="chip outline">Did you know</span><p id="rsTip"></p></div></div></div></div>`;
  document.body.append(ov);
  let cancelled = false, tipI = 0, cat = "any", artShown = false;
  $("#rsCancel", ov).onclick = () => { cancelled = true; ov.remove(); toast("Cancelled. Nothing was changed."); };
  const showTip = () => { const pool = [...(TIPS[cat] || []), ...TIPS.any]; $("#rsTip", ov).textContent = pool[tipI++ % pool.length]; };
  showTip();
  const tipTimer = setInterval(showTip, 5200);
  const t0 = Date.now();
  const clock = setInterval(() => { const el = $("#rsTime", ov); if (el) el.textContent = ((Date.now() - t0) / 1000).toFixed(1) + "s"; }, 100);
  const seen = new Set();
  // reveal at a readable pace even when a stage finishes in milliseconds (demo mode)
  let shown = 0;
  const openSet = new Set();
  const paint = (p, sid) => {
    const st = p.stages;
    const isDone = (x) => ["done", "warn", "skipped", "error"].includes(x.status);
    if (shown < st.length && isDone(st[shown])) shown++;  // reveal one finished stage per tick
    const list = $("#rsStages", ov);
    if (list.children.length !== st.length || list.querySelector(".small")) list.innerHTML = st.map(() => "<li></li>").join("");
    st.forEach((x, i) => {
      const status = i < shown ? x.status : i === shown ? "running" : "pending";
      const open = i < shown && x.items?.length && (i === shown - 1 || openSet.has(i));
      const meta = i < shown && x.status !== "skipped" ? `<span class="ms">${x.ms < 1000 ? x.ms + " ms" : (x.ms / 1000).toFixed(1) + " s"}${x.calls ? ` · ${x.calls} AI call${x.calls > 1 ? "s" : ""}` : ""}</span>` : "";
      const html = `<span class="ic">${STAGE_ICON[status] ?? ""}</span>
        <div><div class="t">${esc(x.title)}${meta}${i < shown && x.items?.length && !open ? `<span class="more">details</span>` : ""}</div>
        <div class="a">${esc(i < shown ? x.summary || x.about : x.about)}</div>
        ${open ? `<ul class="it">${x.items.slice(0, 6).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}</div>`;
      const li = list.children[i];
      const cls = `rs-st ${status}`;
      if (li.className !== cls) li.className = cls;
      if (li.dataset.h !== html) { li.innerHTML = html; li.dataset.h = html; }
      li.onclick = () => { openSet.has(i) ? openSet.delete(i) : openSet.add(i); };
      if (status === "running" && li.dataset.scrolled !== "1") { li.dataset.scrolled = "1"; li.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    });
    $("#rsBar", ov).style.width = `${Math.round((shown / st.length) * 100)}%`;
    $("#rsCalls", ov).textContent = `${p.calls} AI call${p.calls === 1 ? "" : "s"} · ${p.tokens.toLocaleString()} tokens`;
    const catSt = st.find((x) => x.id === "category");
    if (catSt?.status === "done") {
      const k = Object.entries({ food: "Food", cosmetics: "Cosmetics", pharma: "Pharma", supplements: "supplement", household: "Household", general: "General" })
        .find(([, v]) => (catSt.summary || "").includes(v));
      if (k) cat = k[0];
    }
    if (!artShown && st[0] && ["done", "warn"].includes(st[0].status)) {
      artShown = true;
      $("#rsArt", ov).innerHTML = `<img src="/api/session/${sid}/render/v1?dpi=40" alt="Artwork being analysed"><span class="beam"></span>`;
    }
    const revealed = new Set(st.slice(0, shown).map((x) => x.id));
    for (const f of p.feed) {
      const key = f.t + f.text;
      if (seen.has(key) || (f.stage && !revealed.has(f.stage))) continue;  // a finding appears with its stage
      seen.add(key);
      const d = document.createElement("div");
      d.className = "rs-f " + (f.kind || "");
      d.innerHTML = `<span>${f.t.toFixed(1)}s</span>${esc(f.text)}`;
      $("#rsFeed", ov).prepend(d);
    }
    return { all: shown >= st.length, behind: st.filter(isDone).length > shown };
  };
  try {
    const f = new FormData();
    f.append("email", email);
    f.append("mode", mode);
    f.append("stream", "1");
    if (S.sampleProduct && !S.files.artwork) f.append("sample_product", S.sampleProduct);
    if (S.samplePack && !S.files.artwork) f.append("sample_pack", S.samplePack);
    f.append("category", S.category || "auto");
    if (S.files.artwork) f.append("artwork", S.files.artwork);
    if (S.files.sheet) f.append("sheet", S.files.sheet);
    if (S.files.request) f.append("request_file", S.files.request);
    const start = await api("/api/session", { method: "POST", form: f });
    const sid = start.sid;
    let last = start;
    while (!cancelled) {
      const v = paint(last.progress, sid);
      if (last.job === "error") throw new Error(last.progress.error || "The analysis failed.");
      if (last.job === "done" && v.all) break;
      const catchUp = v.behind || last.job === "done";
      await new Promise((r) => setTimeout(r, catchUp ? 280 : 650));
      if (!catchUp) last = await api(`/api/session/${sid}/progress`);
    }
    if (cancelled) return;
    const st = await api(`/api/session/${sid}`);
    await new Promise((r) => setTimeout(r, 500));
    S.st = st; S.vt = {}; S.chat = {}; S.signed = {}; S.sel = null; S.renderTick = Date.now();
    go(mode === "validate" ? "launch" : "understand");
  } catch (e) { if (!cancelled) toast(e.message, true); }
  finally { clearInterval(tipTimer); clearInterval(clock); ov.remove(); }
}

// ------------------------------------------------------------------ homepage
const ICON = {
  read: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 4h10l6 6v10H4z"/><path d="M14 4v6h6M8 14h8M8 17h5"/></svg>`,
  reason: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8 7.5l3 8M16 7.5l-3 8M8.5 6h7"/></svg>`,
  ask: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 5h16v11H9l-5 4z"/><path d="M10 9.5a2 2 0 1 1 2.5 2c-.4.2-.5.5-.5 1"/><circle cx="12" cy="14.6" r=".4"/></svg>`,
  apply: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 20l4-1 11-11-3-3L5 16z"/><path d="M14 6l3 3"/></svg>`,
  check: `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/></svg>`,
};
const CATCH = [
  ["Knock-on changes", "A new pack size changes the net weight, the ounces, servings per container and the barcode, not just one number.", "480g → NET WT 21.2 OZ (1 LB 5.2 OZ) 600g · About 7 servings"],
  ["Claims that stop being true", "Swap an ingredient and the claims follow: a vegan claim becomes valid, a ‘no added sugar’ badge has to go.", "Honey → date syrup: vegan ✓ · NO ADDED SUGAR ✕ (21 CFR 101.60)"],
  ["Lookalike traps", "Changing the oil must not touch Sunflower Seeds. Similar wording is shown and left alone on purpose.", "Vegetable Oil (…) → Sunflower Oil · Sunflower Seeds unchanged"],
  ["Conflicts between documents", "When the artwork, the content sheet and the email disagree, you are asked, not guessed for.", "Honey 1% on artwork vs 9% in the content sheet"],
  ["Hidden and unreadable text", "Text covered by other artwork, and glyphs that cannot be read with confidence, go to a person.", "EU nutrition table hidden under the US panel"],
  ["Print-level defects", "Barcodes decoded from the bars, type measured in millimetres, contrast sampled from pixels.", "UPC 1 20000 00003 6 ✓ · ingredient ‘o’ 1.19 mm < 1.59 mm"],
];
const FAQ = [
  ["What files can I use?", "Vector PDFs exported from packaging tools work best: text, fonts and layers are read exactly. Multi-page proofs are laid side by side. Images (PNG, JPG, WEBP, TIFF) are read with OCR; edits on images are applied as patches and flagged for the designer."],
  ["Does it change my original file?", "No. Approved rows are applied to a copy (draft v2). The engine edits only the drawing instructions inside each approved change; a pixel comparison proves nothing else on the file moved."],
  ["Where is AI used, and what if it is wrong?", "A language model reads the request, looks for knock-on effects the rules missed and writes designer instructions. Code checks every quote, element and cell it returns; its suggestions start unapproved and can never fail a check on their own."],
  ["Is it only for food packs?", "No. The product type is detected from the pack and the content sheet (or chosen by you) and picks the rule pack: food, cosmetics and fragrance, pharmaceuticals, dietary supplements, household chemicals, or general merchandise such as footwear, toys and electronics. Conditional rules apply to any pack when their trigger is printed: button batteries, wireless devices, toys for small children, Prop 65, aerosols, germ-kill claims, recyclable and Made in USA claims, textile fibre content."],
  ["What can I upload?", "Artwork as PDF, Illustrator (PDF-compatible), SVG or an image. The request as typed text, an e-mail file (.eml: its attachments become the artwork and the content sheet), a Word or PDF brief. Content sheets as Excel (label/value or table layout), CSV or JSON."],
  ["Why does it take a few seconds?", "The work is split into small steps, each with one job and a code check after it, instead of one big prompt. You see every step, its result and its AI calls while it runs, and again in the workspace as an audit trail."],
  ["Which regulations does it check?", "US rules for the prototype. Food: net quantity (21 CFR 101.105), Nutrition Facts (101.9), ingredients (101.4), claims (101.60), allergens (FALCPA). Cosmetics: 21 CFR 701, warnings (740), MoCRA adverse-event contact. Pharma: NDC format and consistency (207.35), Rx only (201.100), lot and expiry (201.17), strength and quantity. Every pack: GS1 GTIN check digits and variant rules, country of origin. Summaries are for prototyping, not legal advice."],
  ["Can I check an artwork without changing it?", "Yes. Choose ‘Validate artwork’, upload the artwork and its approved content sheet, and get a launch check with every finding marked on the proof."],
  ["What happens to my files?", "They stay on this server for a few hours to build your results, then they are deleted. Nothing is shared with other users."],
];

function viewHome(m) {
  const prods = S.products;
  const sel = prods.find((p) => p.record_id === S.sampleProduct);
  const pack = !S.files.artwork && S.packs.find((p) => p.id === S.samplePack);
  const artName = S.files.artwork?.name || (sel ? `${sel.product_name} (benchmark ${sel.record_id})` : pack ? `${pack.brand} · ${pack.name.toLowerCase()} (sample, fictional brand)`
    : "Dancing Fish Berry Crunch · 480 g US carton (sample)");
  const artThumb = S.files.artwork ? (S.artPreview || "") : (sel ? `assets/bench/${sel.record_id}.jpg` : pack ? pack.thumb : "assets/sample_thumb.png");
  const sample = S.samples.find((x) => x.id === S.sample) || S.samples[0];
  const prompt = S.emailText ?? (sel ? "" : pack ? pack.email : sample?.text ?? "");
  m.innerHTML = `
  <section class="hero2"><div class="home-wrap">
    <div>
      <div class="kicker">Packaging artwork, revised and verified</div>
      <h1>Change the pack.<br><em>Keep the launch date.</em></h1>
      <p class="sub">Upload the current artwork and say what changed: a cereal carton, a perfume box, a shoe box or a drug carton. BriefLine finds every element on the pack that has to move, writes the designer's brief, applies the approved edits to the file, and checks the result against the rules for that product type and your approved content before it goes to print.</p>
      <div class="cta-row"><button class="btn primary big" data-home="start-revise">Start a revision ⟶</button>
        <button class="btn big" data-home="start-validate">Validate an artwork</button></div>
      <div class="trustline"><span>Food, cosmetics, pharma, supplements, household, any carton</span><span>Vector PDFs and images</span><span>Every change traced to its source</span><span>AI proposes, code verifies</span></div>
    </div>
    <div class="shot">
      <div class="frame"><div class="bar"><i></i><i></i><i></i></div><div class="img"><img src="assets/carton_hero.jpg" alt="Packaging dieline with review pins">
        <span class="pinx" style="left:13%;top:63%;background:#5b3991;animation-delay:.3s">1</span>
        <span class="pinx" style="left:12%;top:47%;background:#5b3991;animation-delay:.5s">4</span>
        <span class="pinx" style="left:93%;top:44%;background:#2a66d9;animation-delay:.7s">7</span>
        <span class="pinx" style="left:15%;top:17%;background:#2a66d9;animation-delay:.9s">13</span></div></div>
      <div class="float" style="left:0;top:34px;width:230px"><b>5 requested → 26 rows</b><span class="muted">including servings, ounces, claims and the barcode the email never mentioned</span></div>
      <div class="float" style="right:-6px;top:170px;width:250px"><b><span class="chip requested">R1</span> Net weight</b>
        <div class="row-mini"><span class="muted">was</span><span style="text-decoration:line-through;color:var(--bad)">480g</span>
        <span class="muted">now</span><span style="color:var(--good);font-weight:700">NET WT 21.2 OZ (1 LB 5.2 OZ) 600g</span>
        <span class="muted">rule</span><span class="mono">21 CFR 101.105</span></div></div>
      <div class="float" style="left:30px;bottom:0;width:270px"><b>Launch check</b><div class="row-flex" style="flex-wrap:wrap;gap:6px">
        <span class="chip pass">4 verified</span><span class="chip review">4 for designer</span><span class="chip pass">0 unexpected pixels</span></div></div>
    </div>
  </div></section>

  <section class="sec-tight"><div class="home-wrap">
    <div class="stats">
      <div><b>100%</b><span>status accuracy on the 500-product Esko AIForge benchmark</span></div>
      <div><b>0</b><span>false alarms on the 100 compliant products</span></div>
      <div><b>5 → 26</b><span>requested changes vs. brief rows found on the sample email</span></div>
      <div><b>0</b><span>unexpected pixel changes across every revision test</span></div>
    </div>
  </div></section>

  <section class="sec" id="start" style="padding-top:40px"><div class="home-wrap">
    <div class="kicker">Start here</div>
    <h2>${S.mode === "validate" ? "Check an artwork before it goes to print" : "Describe the change. We'll do the rest."}</h2>
    <p class="lead">${S.mode === "validate" ? "Upload the artwork and its approved content sheet. You get a launch check with every finding explained and marked on the proof."
      : "Upload the current artwork (PDF or image) and the content sheet if you have one, then write the change the way you'd email it."}</p>
    <div class="composer">
      <div class="composer-h"><div class="seg"><button data-mode="revise" class="${S.mode === "revise" ? "on" : ""}">Revise artwork</button>
        <button data-mode="validate" class="${S.mode === "validate" ? "on" : ""}">Validate artwork</button></div>
        <label class="catpick"><span class="muted small">Product type</span><select id="hCat" class="input">${CATEGORIES.map(([k, l]) =>
          `<option value="${k}" ${S.category === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <span class="muted small catrules">${S.category === "auto" ? "US rules · detected from the pack" : "US · " + CAT_RULES[S.category]}</span></div>
      <div class="composer-b">
        <div class="composer-files">
          <label class="fdrop" id="dArt"><div class="lab">Artwork <span class="muted tiny">PDF, AI, SVG, PNG, JPG, TIFF</span></div>
            <div class="ph" style="${artThumb ? `background-image:url(${artThumb})` : ""}">${artThumb
              ? `<span class="ph-up">${UP_ICON}<b>${S.files.artwork ? "Replace" : "Upload your"} artwork</b></span>`
              : `<span class="ph-empty">${UP_ICON}<b>Drop a file or click to upload</b></span>`}</div>
            <div class="nm">${esc(artName)}</div>
            ${upRow(!!S.files.artwork, "artwork")}
            <input type="file" id="hArt" accept="application/pdf,.ai,.svg,image/png,image/jpeg,image/webp,image/tiff" hidden></label>
          <label class="fdrop" id="dSheet"><div class="lab">Content sheet <span class="muted tiny">XLSX, CSV, JSON · optional</span></div>
            <div class="nm">${esc(S.files.sheet?.name || (S.files.artwork ? "None (optional)" : sel ? `Approved content for ${sel.record_id}` : pack ? (pack.id === "shoebox" ? "AeroPace 3 product sheet (sample)" : "None (optional)") : "Berry Crunch content sheet (sample)"))}</div>
            ${upRow(!!S.files.sheet, "content sheet")}
            <input type="file" id="hSheet" accept=".xlsx,.xlsm,.csv,.json" hidden></label>
          ${S.mode === "revise" ? `<label class="fdrop" id="dReq"><div class="lab">Request file <span class="muted tiny">EML, DOCX, PDF, TXT · optional</span></div>
            <div class="nm">${esc(S.files.request?.name || "Or drop the e-mail itself: attachments become the artwork and sheet")}</div>
            ${upRow(!!S.files.request, "request file")}
            <input type="file" id="hReq" accept=".eml,.msg,.docx,.pdf,.txt,.md,.html" hidden></label>` : ""}
          ${S.files.artwork || S.files.sheet || S.files.request || sel || pack ? `<button class="btn ghost small" id="resetFiles">↺ Back to the sample carton</button>` : ""}
        </div>
        <div class="composer-p">
          ${S.mode === "revise" ? `
            <div class="samples">${pack ? `<button class="on">${esc(pack.name)} · sample request</button>` : S.samples.map((x) => `<button data-sample="${x.id}" class="${!sel && !S.files.artwork && x.id === (sample && sample.id) && S.emailText == null ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>
            <textarea id="hPrompt" class="input" placeholder="Describe the change, or paste the email from your product team. For example: We're moving from 480 g to 600 g, replacing honey with date syrup, and replace “old line” with “new line”.">${esc(prompt)}</textarea>`
          : `<div style="font-weight:700">What the launch check covers</div>
            <div class="checks-list"><div>Approved content vs artwork, field by field</div><div>Net quantity: units, maths, placement</div>
              <div>Food: Nutrition Facts maths, allergens, claims</div><div>Cosmetics: INCI list, warnings, MoCRA contact</div>
              <div>Pharma: NDC, Rx only, strength, lot/expiry</div><div>Any pack: GTIN check digit, origin, codes on every panel</div>
              <div>Barcode decoded from the bars</div><div>Minimum type size, measured; hidden text</div></div>
            <div class="muted small">No prompt needed. Upload an approved content workbook (Product Info / Ingredients & Allergens / Nutrition / Claims & Storage) to compare field by field.</div>`}
          <div class="composer-f"><span class="muted tiny">Files are deleted from this server after a few hours.</span>
            <button class="btn primary big" id="hGo">${S.mode === "validate" ? "Run launch check ⟶" : "Analyse the change ⟶"}</button></div>
        </div>
      </div>
    </div>
    ${S.packs.length ? `<div style="margin-top:26px" class="row-flex"><b>Not food? Try another kind of pack</b>
      <span class="muted small">Fictional brands with planted errors · each comes with a sample change request</span></div>
      <div class="gallery packs">${S.packs.map((p) => `<div class="gcard ${S.samplePack === p.id && !S.files.artwork ? "on" : ""}" data-pack="${p.id}">
        <div class="gi" style="background-image:url(${p.thumb})"></div>
        <div class="gb"><div class="gn">${esc(p.brand)}</div><div class="gt"><span class="chip outline">${esc(p.category_label)}</span> ${esc(p.name)}</div></div></div>`).join("")}</div>` : ""}
    ${prods.length ? `<div style="margin-top:26px" class="row-flex"><b>Or pick a food product from the Esko AIForge benchmark</b>
      <span class="muted small">Synthetic 2-page proofs with known, injected issues</span></div>
      <div class="gallery">${prods.map((p) => `<div class="gcard ${S.sampleProduct === p.record_id && !S.files.artwork ? "on" : ""}" data-prod="${p.record_id}">
        <div class="gi" style="background-image:url(assets/bench/${p.record_id}.jpg)"></div>
        <div class="gb"><div class="gn">${esc(p.product_name)}</div>
        <div class="gt">${esc(p.injected_issue_types.split(";").map((t) => t.toLowerCase().replace(/_/g, " ")).join(" · ") || "no injected issues")}</div></div></div>`).join("")}</div>` : ""}
  </div></section>

  <section class="sec" id="how" style="background:var(--surface);border-top:1px solid var(--line);border-bottom:1px solid var(--line)"><div class="home-wrap">
    <div class="kicker">How it works</div><h2>From a request to a print-checked file, with a person in control</h2>
    <p class="lead">Each step is engineering you can inspect. The language model only does what code cannot, and code checks everything it says.</p>
    <div class="steps5">
      <div class="s5"><div class="ic">${ICON.read}</div><h4>Read</h4><p>Vector text, fonts, colours, layers and drawing order straight from the PDF; panels from the dieline; OCR for images.</p></div>
      <div class="s5"><div class="ic">${ICON.reason}</div><h4>Reason</h4><p>Twelve narrow steps: the request is split into asks, each ask checked for coverage, each change linked to a printed element, then rules, two independent AI critics and a judge.</p></div>
      <div class="s5"><div class="ic">${ICON.ask}</div><h4>Ask</h4><p>Only what's missing or conflicting, each question with its evidence and a recommended answer.</p></div>
      <div class="s5"><div class="ic">${ICON.apply}</div><h4>Apply</h4><p>Approved rows are typeset into the PDF in the pack's own fonts. Nothing else on the file changes.</p></div>
      <div class="s5"><div class="ic">${ICON.check}</div><h4>Validate</h4><p>The draft is re-read, pixel-diffed and checked against FDA, GS1 and the approved content.</p></div>
    </div>
  </div></section>

  <section class="sec-tight"><div class="home-wrap"><div class="harness">
    <div><div class="kicker">Under the hood</div><h3>Many small, checked jobs instead of one big prompt</h3>
      <p class="muted">A single prompt that does everything fails in ways nobody can see. BriefLine splits the work so every step can be tested, timed and shown to you while it runs.</p></div>
    <ol class="hsteps">${[["Plan", "Split the request into atomic asks, each with its verbatim quote", "AI"], ["Extract", "Typed changes with old and new values, the asks as a checklist", "AI"],
      ["Coverage", "Every ask must become a change; a focused call repairs any gap", "code + AI"], ["Ground", "Search offers candidates, the model only picks among them", "code + AI"],
      ["Rules", "Knock-ons with citations, per product type", "code"], ["Critics", "Regulatory and consistency reviews, each with its own brief", "AI"],
      ["Judge", "Drops suggestions the artwork doesn't support", "AI"], ["Fit & verify", "Dry-run in the pack's fonts, then re-read and pixel-diff", "code"]]
      .map(([t, d, w], i) => `<li><b>${i + 1}. ${t}</b><span>${d}</span><i class="chip ${w === "code" ? "outline" : "requested"}">${w}</i></li>`).join("")}</ol>
  </div></div></section>

  <section class="sec" id="showcase"><div class="home-wrap split2">
    <div class="compare" id="cmp" style="--cut:${S.heroCut}%"><img src="assets/back_after.jpg" alt="Back panel after the approved changes"><img class="after" src="assets/back_before.jpg" alt="Back panel before">
      <span class="tag chip requested" style="left:12px">After</span><span class="tag chip outline" style="right:12px">Before</span>
      <div class="handle"><b>⇆</b></div><input type="range" min="0" max="100" value="${S.heroCut}" aria-label="Compare before and after"></div>
    <div><div class="kicker">Real output, not a mock-up</div><h2>The edit lands in the file, in the pack's own typeface</h2>
      <p class="lead">Drag to compare the back panel of the sample carton before and after the approved changes.</p>
      <ul class="bullets">
        <li><i>1</i><div><b>Tagline set in the embedded Acorn font</b><span>Same 13.7 pt, same purple, balanced line breaks measured from the glyphs.</span></div></li>
        <li><i>2</i><div><b>Ingredient list re-justified</b><span>Sunflower Oil and Date Syrup (TBC%) set in place; Sunflower Seeds untouched.</span></div></li>
        <li><i>3</i><div><b>Barcode removed, GS1 placeholder left</b><span>A new pack size needs a new GTIN, so the old code can't stay.</span></div></li>
        <li><i>4</i><div><b>Proven containment</b><span>Every changed pixel belongs to an approved row. Anything else blocks print.</span></div></li>
      </ul></div>
  </div></section>

  <section class="sec" style="background:var(--surface);border-top:1px solid var(--line);border-bottom:1px solid var(--line)"><div class="home-wrap">
    <div class="kicker">What it catches</div><h2>The changes an email never mentions</h2>
    <div class="catch">${CATCH.map(([h, p, ex], i) => `<div class="card"><span class="chip ${["requested", "knock_on", "ai", "conflict", "review", "pass"][i]}">${String(i + 1).padStart(2, "0")}</span>
      <h4>${h}</h4><p>${p}</p><div class="ex">${esc(ex)}</div></div>`).join("")}</div>
  </div></section>

  <section class="sec dark" id="validation"><div class="home-wrap split2">
    <div><div class="kicker">Validation built in</div><h2 style="color:#fff">A launch check that shows its working</h2>
      <p class="lead">Every finding comes with the measured value, the expected value, the rule it comes from and its place on the artwork. Definite errors block print; anything uncertain goes to a person.</p>
      <div class="tech">
        <div><b>Barcode from geometry</b><span>UPC-A decoded from the bar rectangles; check digit and magnification measured.</span></div>
        <div><b>Type size in millimetres</b><span>Lowercase ‘o’ rendered at 1200 dpi and measured against 1/16 in.</span></div>
        <div><b>Pixel-diff containment</b><span>Before/after renders compared; every change must belong to an approved row.</span></div>
        <div><b>Approved content match</b><span>Name, quantity, barcode, ingredients, allergens, nutrients, claims, storage.</span></div>
        <div><b>Hidden text</b><span>Text drawn under opaque artwork is found from the drawing order.</span></div>
        <div><b>Rules as code</b><span>FDA 21 CFR 101, FALCPA and GS1, each finding with its citation.</span></div>
      </div></div>
    <div class="vcard"><div class="vh"><span style="font-size:26px">⛔</span><div><div class="big">Not ready to print</div><small style="color:#9c96ba">Dancing Fish Berry Crunch · draft v2</small></div></div>
      <div class="vline"><span class="chip fail">fail</span><div>Total Fat %DV printed 2.2%, should be 19%<small>15 g ÷ 78 g = 19.2% · 21 CFR 101.9(c)</small></div><span class="mono" style="color:#9c96ba">F1</span></div>
      <div class="vline"><span class="chip fail">fail</span><div>Tree nuts listed only as “may contain”<small>Almonds, pecans, walnuts are ingredients · FALCPA</small></div><span class="mono" style="color:#9c96ba">F2</span></div>
      <div class="vline"><span class="chip fail">fail</span><div>Ingredient text ‘o’ is 1.19 mm, minimum 1.59 mm<small>Measured from rendered glyphs · 21 CFR 101.2(c)</small></div><span class="mono" style="color:#9c96ba">V3</span></div>
      <div class="vline"><span class="chip review">review</span><div>Net weight set in a stand-in font<small>Embedded subset lacks the glyphs · designer to re-set</small></div><span class="mono" style="color:#9c96ba">R1</span></div>
      <div class="vline"><span class="chip pass">pass</span><div>UPC 1 20000 00003 6 decodes, check digit valid<small>0.28 mm module · 85% magnification</small></div><span class="mono" style="color:#9c96ba">V1</span></div>
      <div class="vline"><span class="chip pass">pass</span><div>All changed pixels inside approved rows<small>5 regions · 0 unexpected</small></div><span class="mono" style="color:#9c96ba">D</span></div>
    </div>
  </div></section>

  <section class="sec"><div class="home-wrap">
    <div class="kicker">Built for the people in the loop</div><h2>One brief, three jobs made easier</h2>
    <div class="roles">
      <div class="card"><h4>Brand manager</h4><div class="muted small">Asks for the change</div><ul><li>Writes the change the way they'd email it</li><li>Answers only real questions</li><li>Approves each row with its source</li></ul></div>
      <div class="card"><h4>Design studio</h4><div class="muted small">Makes the change</div><ul><li>Gets exact text, font, size, colour and position</li><li>Receives a draft v2 and a numbered redline</li><li>Knows exactly what must not change</li></ul></div>
      <div class="card"><h4>Regulatory &amp; QA</h4><div class="muted small">Signs it off</div><ul><li>Sees every rule with its citation</li><li>Gets measured evidence, not opinions</li><li>Signs off the items that need a person</li></ul></div>
    </div>
  </div></section>

  <section class="sec" id="benchmark" style="background:var(--surface);border-top:1px solid var(--line);border-bottom:1px solid var(--line)"><div class="home-wrap bench">
    <div><div class="kicker">Measured, not claimed</div><h2>Esko AIForge benchmark: 500 products</h2>
      <p class="lead">Synthetic two-page proofs with approved content sheets and injected issues (100 PASS, 320 FAIL, 80 REVIEW). Scored with the benchmark's own evaluator. No language model involved in this check.</p>
      <table class="bt" style="margin-top:18px"><tr><th>Split</th><th>Status accuracy</th><th>Finding F1</th><th>False alarms on PASS</th></tr>
        <tr><td>Train (350)</td><td>100%</td><td>99.9%</td><td>0%</td></tr><tr><td>Validation (75)</td><td>100%</td><td>100%</td><td>0%</td></tr>
        <tr><td>Test (75)</td><td>100%</td><td>100%</td><td>0%</td></tr><tr><td><b>All 500</b></td><td><b>100%</b></td><td><b>99.9%</b></td><td><b>0%</b></td></tr></table>
      <p class="muted small" style="margin-top:12px">Clean vector text and consistency rules only: this benchmark does not measure legal compliance or real-world photos. 500 products checked in under 2 seconds.</p></div>
    <div>${[["Allergen statement missing", 44, 44], ["Barcode mismatch", 71, 71], ["Claim added", 61, 61], ["Claim missing", 58, 58], ["Ingredient missing", 61, 61],
      ["Net quantity mismatch", 52, 52], ["Nutrient missing", 52, 52], ["Nutrition value mismatch", 48, 49], ["Unreadable text → review", 80, 80],
      ["Product name mismatch", 53, 53], ["Serving size mismatch", 56, 56], ["Storage instruction missing", 63, 63]].map(([n, h, t]) =>
      `<div class="barrow"><span>${n}</span><div class="b"><i style="width:${(h / t) * 100}%"></i></div><span class="mono">${h}/${t}</span></div>`).join("")}</div>
  </div></section>

  <section class="sec" id="faq"><div class="home-wrap" style="max-width:860px">
    <div class="kicker">Questions</div><h2>Good to know</h2>
    <div class="faq">${FAQ.map(([q, a]) => `<details><summary>${q}</summary><p>${a}</p></details>`).join("")}</div>
  </div></section>

  <div class="home-wrap"><div class="finalcta"><div><h2>Try it on your own artwork</h2><p>A PDF or an image and one sentence is enough.</p></div>
    <button class="btn big" data-home="start-revise">Start a revision ⟶</button></div>
    <div class="footer"><span><b>BriefLine</b> · prototype built for the Esko AIForge hackathon 2026. Not an Esko product.</span>
      <span>Regulatory notes are summaries for prototyping, not legal advice.</span></div></div>`;

  // composer wiring
  const pickArt = (file) => {
    if (!file) return;
    S.files.artwork = file; S.sampleProduct = null; S.samplePack = null;
    S.artPreview = file.type.startsWith("image/") ? URL.createObjectURL(file) : "";
    if (S.emailText == null && S.mode === "revise") S.emailText = "";
    viewHome(m); $("#start").scrollIntoView({ block: "start" });
  };
  $("#hArt").onchange = (e) => pickArt(e.target.files[0]);
  $("#hReq")?.addEventListener("change", (e) => { S.files.request = e.target.files[0] || null; if (S.files.request) { S.sampleProduct = null; S.samplePack = null; if (S.emailText == null) S.emailText = ""; } viewHome(m); $("#start").scrollIntoView({ block: "start" }); });
  const rq = $("#dReq");
  rq?.addEventListener("dragover", (e) => { e.preventDefault(); rq.classList.add("over"); });
  rq?.addEventListener("dragleave", () => rq.classList.remove("over"));
  rq?.addEventListener("drop", (e) => { e.preventDefault(); rq.classList.remove("over"); S.files.request = e.dataTransfer.files[0] || null; S.sampleProduct = null; S.samplePack = null; if (S.emailText == null) S.emailText = ""; viewHome(m); $("#start").scrollIntoView({ block: "start" }); });
  $("#hSheet").onchange = (e) => { S.files.sheet = e.target.files[0] || null; viewHome(m); $("#start").scrollIntoView({ block: "start" }); };
  const dz = $("#dArt");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("over"); pickArt(e.dataTransfer.files[0]); });
  $("#hPrompt")?.addEventListener("input", (e) => (S.emailText = e.target.value));
  $$("[data-sample]").forEach((b) => (b.onclick = () => { S.sample = b.dataset.sample; S.emailText = null; S.sampleProduct = null; S.samplePack = null; S.files = { artwork: null, sheet: null, request: null }; viewHome(m); $("#start").scrollIntoView({ block: "start" }); }));
  $$("[data-mode]").forEach((b) => (b.onclick = () => { S.mode = b.dataset.mode; viewHome(m); $("#start").scrollIntoView({ block: "start" }); }));
  $("#hCat").onchange = (e) => { S.category = e.target.value; $(".catrules").textContent = S.category === "auto" ? "US rules · detected from the pack" : "US · " + CAT_RULES[S.category]; };
  $$("[data-pack]").forEach((c) => (c.onclick = () => {
    S.samplePack = c.dataset.pack; S.sampleProduct = null; S.files = { artwork: null, sheet: null, request: null }; S.emailText = null; S.category = "auto";
    viewHome(m); $("#start").scrollIntoView({ block: "start" });
    toast(S.mode === "validate" ? "Sample pack selected. Run the launch check." : "Sample pack selected with its change request. Edit it or analyse as is.");
  }));
  $$("[data-prod]").forEach((c) => (c.onclick = () => {
    S.sampleProduct = c.dataset.prod; S.samplePack = null; S.files = { artwork: null, sheet: null, request: null };
    if (S.mode === "revise") S.emailText = "";
    viewHome(m); $("#start").scrollIntoView({ block: "start" });
    toast(S.mode === "validate" ? "Benchmark product selected. Run the launch check." : "Benchmark product selected. Describe a change, or switch to Validate.");
  }));
  $("#resetFiles")?.addEventListener("click", (e) => { e.preventDefault(); S.files = { artwork: null, sheet: null, request: null }; S.sampleProduct = null; S.samplePack = null; S.emailText = null; viewHome(m); $("#start").scrollIntoView({ block: "start" }); });
  $("#hGo").onclick = () => { if (S.mode === "revise") S.emailText = $("#hPrompt").value; analyse(); };
  $$("[data-home]").forEach((b) => (b.onclick = () => { S.mode = b.dataset.home.endsWith("validate") ? "validate" : "revise"; viewHome(m); $("#start").scrollIntoView({ behavior: "smooth" }); }));
  const cmp = $("#cmp");
  $("input", cmp).addEventListener("input", (e) => { S.heroCut = +e.target.value; cmp.style.setProperty("--cut", S.heroCut + "%"); });
}

// ------------------------------------------------------------------ 2. understand
function viewUnderstand(m) {
  const st = S.st, a = art();
  const visible = a.elements.filter((e) => !e.hidden);
  const hidden = a.elements.filter((e) => e.hidden);
  const marks = a.elements.filter((e) => e.kind === "logo");
  const mainPanels = a.panels.filter((p) => p.row === "main" && !p.name.startsWith("Glue"));
  const typeLabel = { net_quantity: "Pack size", ingredient_replace: "Ingredient swap", ingredient_add: "New ingredient", ingredient_remove: "Remove ingredient",
    copy_replace: "Copy change", copy_remove: "Remove copy", copy_add: "New copy", barcode: "Barcode", claim_change: "Claim", nutrition_change: "Nutrition", other: "Other" };
  m.innerHTML = `<div class="view">
    <div class="view-head"><div><h1>What the system read</h1>
      <p>Text comes from the PDF's vector content, not OCR: exact characters, fonts, sizes, colours and drawing order. Dieline guides are filtered by layer, panels come from the cut and crease lines, and the product type picks the rule pack.</p></div>
      <div class="actions">${st.mode === "validate" ? `<button class="btn primary" data-go="launch">Open launch check ⟶</button>`
        : `<button class="btn primary" data-go="questions">Answer ${st.progress.questions - st.progress.answered} questions ⟶</button>`}</div></div>
    ${st.input?.note ? `<div class="banner">ℹ ${esc(st.input.note)}</div>` : ""}
    <div class="two">
      <div id="vU"></div>
      <div class="grid">
        <div class="tiles">
          <div class="tile"><b>${mainPanels.length}</b><span>panels from dieline</span></div>
          <div class="tile"><b>${visible.length}</b><span>printed elements</span></div>
          <div class="tile" style="${hidden.length ? "border-color:#f3c3c3" : ""}"><b style="color:${hidden.length ? "var(--bad)" : "inherit"}">${hidden.length}</b><span>hidden text blocks</span></div>
          <div class="tile"><b>${marks.length}</b><span>marks found by vision</span></div>
        </div>
        ${st.category ? `<div class="card"><div class="card-h"><h3>Product type</h3><span class="chip ${st.category.source === "chosen" ? "requested" : "outline"}">${st.category.source === "chosen" ? "chosen" : "detected"}</span>
          <select id="uCat" class="input small" style="margin-left:auto;width:auto">${CATEGORIES.map(([k, l]) => `<option value="${k}" ${(k === st.category.key && st.category.source === "chosen") || (k === "auto" && st.category.source !== "chosen") ? "selected" : ""}>${k === "auto" ? "Auto-detect (" + esc(st.category.label) + ")" : l}</option>`).join("")}</select></div>
          <div class="card-b small"><b>${esc(st.category.label)}</b> rule pack · <span class="muted">${esc(CAT_RULES[st.category.key] || "")}</span>
          <div class="muted tiny" style="margin-top:4px">Evidence: ${esc((st.category.evidence || []).join(", "))}</div></div></div>` : ""}
        ${st.mode === "validate" ? "" : `<div class="card"><div class="card-h"><h3>Requested in the email</h3><span class="chip outline">${st.changes.length}</span>
          <span class="muted tiny" style="margin-left:auto">${st.changes.filter((c) => c.quote_verified).length}/${st.changes.length} quotes verified in the email</span></div>
          ${st.changes.map((c) => `<div class="change"><div class="ft"><span class="chip requested">${typeLabel[c.type] || c.type}</span>
            ${c.quote_verified ? `<span class="chip pass">✓ quote found</span>` : `<span class="chip review">quote not found: check</span>`}</div>
            ${c.old_text || c.new_text ? `<div class="oldnew"><span class="o">${esc(c.old_text || "—")}</span><span class="muted">→</span><span class="n">${esc(c.new_text || "(leave empty)")}</span></div>` : ""}
            <div class="quote">“${esc(c.quote)}”</div></div>`).join("") || `<div class="empty">No specific change could be read. Rephrase the request, e.g. replace "old text" with "new text".</div>`}
        </div>`}
        ${st.notes.length ? `<div class="card"><div class="card-h"><h3>What the email doesn't say</h3></div><div class="card-b" style="padding-top:8px">
          ${st.notes.map((n) => `<div class="list-item" style="padding-left:0">• ${esc(n)}</div>`).join("")}</div></div>` : ""}
        ${hidden.length ? `<div class="card" style="border-color:#f3c3c3"><div class="card-h"><h3>Hidden text found</h3><span class="chip fail">${hidden.length}</span></div>
          <div class="card-b small">${hidden.map((e) => `<div data-focus="${e.id}" style="cursor:pointer;margin-bottom:6px">“${esc(e.text.slice(0, 90))}” <span class="muted">· ${esc(e.location)}</span></div>`).join("")}
          <div class="muted tiny">Present in the file but covered by an opaque shape drawn later. OCR would miss it; plain text extraction would report it as visible copy.</div></div></div>` : ""}
        ${st.harness?.trace ? `<div class="card"><div class="card-h"><h3>How this brief was built</h3>
          <span class="chip outline">${st.harness.trace.calls} AI calls · ${st.harness.trace.elapsed}s</span></div>
          <div class="card-b"><ol class="trace">${st.harness.trace.stages.filter((x) => x.status !== "pending").map((x) => `<li class="${x.status}">
            <b>${esc(x.title)}</b><span class="muted tiny">${x.status === "skipped" ? "skipped" : (x.ms < 1000 ? x.ms + " ms" : (x.ms / 1000).toFixed(1) + " s") + (x.calls ? ` · ${x.calls} AI` : " · code")}</span>
            <div class="small">${esc(x.summary)}</div>${x.items?.length ? `<details><summary class="tiny">details</summary><ul>${x.items.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></details>` : ""}</li>`).join("")}</ol>
          ${st.harness.judged_out?.length ? `<div class="tiny muted" style="margin-top:8px"><b>Dropped by the judge:</b> ${st.harness.judged_out.map((x) => esc(`${x.element}: ${(x.reason || "").replace(/^dropped:\s*/, "")}`)).join(" · ")}</div>` : ""}
          ${st.harness.uncovered?.length ? `<div class="banner" style="margin-top:8px">Not turned into a change: ${st.harness.uncovered.map((a) => "“" + esc(a.quote) + "”").join(", ")}. Check the brief or rephrase.</div>` : ""}
          </div></div>` : ""}
      </div></div></div>`;
  const legend = `<span><i style="background:#2a66d9"></i>Ingredients</span><span><i style="background:#0e7490"></i>Nutrition</span><span><i style="background:#c026d3"></i>Claims</span><span><i style="background:#11865a"></i>Marks (vision)</span><span><i style="background:#cf3b3b"></i>Hidden</span>`;
  const v = new Viewer($("#vU"), { id: "u", src: src("v1"), height: 660, legend, onPick: (_, el) => el && focusEl(v, el) });
  v.overlay(panelsSvg() + elementsSvg());
  $$("[data-focus]").forEach((d) => (d.onclick = () => focusEl(v, d.dataset.focus)));
  $("#uCat")?.addEventListener("change", async (e) => {
    try { S.st = await api(`/api/session/${st.sid}/category`, { method: "POST", json: { category: e.target.value } });
      toast(`Rule pack: ${S.st.category.label}. Brief and checks re-run.`); render(); } catch (err) { toast(err.message, true); }
  });
}
function focusEl(v, id) {
  const e = elById(id);
  if (!e) return;
  v.overlay(panelsSvg() + elementsSvg() + hlSvg(e.bbox));
  v.zoomTo(e.bbox, 0.4);
  toast(`${e.id} · ${e.kind.replace("_", " ")} · ${e.location}${e.font ? ` · ${e.font} ${e.size} pt` : ""}`);
}

// ------------------------------------------------------------------ 3. questions
function viewQuestions(m) {
  const st = S.st, qs = st.questions;
  const pct = qs.length ? (st.progress.answered / qs.length) * 100 : 100;
  m.innerHTML = `<div class="view">
    <div class="view-head"><div><h1>Questions only you can answer</h1>
      <p>Missing information and conflicts between the email, the artwork and the content sheet. Every answer updates the brief immediately and is recorded as the source of the rows it affects.</p></div>
      <div class="actions"><button class="btn" id="useRec">Use all recommended answers</button><button class="btn primary" data-go="brief">Review the brief ⟶</button></div></div>
    <div class="row-flex" style="margin-bottom:16px"><div class="progress" style="flex:1"><i style="width:${pct}%"></i></div>
      <span class="small" style="font-weight:600">${st.progress.answered} of ${qs.length} answered</span></div>
    <div class="qgrid">${qs.map((q) => {
      const free = q.options.some((o) => /type it|enter/i.test(o));
      return `<div class="card q ${q.answer ? "answered" : ""}">
        <div class="row-flex"><span class="chip ${q.kind}">${q.kind === "missing" ? "Missing info" : q.kind === "conflict" ? "Conflict" : "Confirm"}</span>
          <span class="rid">${q.id}</span><span style="flex:1"></span>${q.affects.map((a) => `<span class="chip outline" data-row-link="${a}" style="cursor:pointer">${a}</span>`).join("")}</div>
        <div class="qt">${esc(q.text)}</div>
        ${q.evidence ? `<div class="evidence">${esc(q.evidence)}</div>` : ""}
        <div class="opts">${q.options.filter((o) => !/type it|enter value/i.test(o)).map((o) => `<button class="opt ${q.answer === o ? "on" : ""}" data-q="${esc(q.key)}" data-v="${esc(o)}">
          ${q.answer === o ? "●" : "○"} ${esc(o)}${o === q.recommended ? `<span class="rec">★ Recommended</span>` : ""}</button>`).join("")}</div>
        <div class="row-flex"><input class="input" placeholder="${free ? "Type the value…" : "Or type a different answer…"}" data-free="${esc(q.key)}"
          value="${q.answer && !q.options.includes(q.answer) ? esc(q.answer) : ""}" style="padding:7px 10px"></div>
      </div>`; }).join("")}</div></div>`;
  $$(".opt").forEach((b) => (b.onclick = () => answer({ [b.dataset.q]: b.dataset.v })));
  $$("[data-free]").forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter" && i.value.trim()) answer({ [i.dataset.free]: i.value.trim() }); }));
  $$("[data-row-link]").forEach((c) => (c.onclick = () => { S.sel = c.dataset.rowLink; go("brief"); }));
  $("#useRec").onclick = () => {
    const p = {};
    qs.forEach((q) => { if (!q.answer && q.recommended) p[q.key] = q.recommended; });
    if (!Object.keys(p).length) return toast("Nothing left to fill with a recommendation.");
    answer(p);
  };
}
async function answer(payload) {
  try {
    const before = S.st.rows.map((r) => r.id + r.new + r.status).join("|");
    S.st = await api(`/api/session/${S.st.sid}/answers`, { method: "POST", json: payload });
    const after = S.st.rows.map((r) => r.id + r.new + r.status).join("|");
    toast(before !== after ? "Answer saved · the brief was updated" : "Answer saved");
    const y = $("#main").scrollTop; render(); $("#main").scrollTop = y;
  } catch (e) { toast(e.message, true); }
}

// ------------------------------------------------------------------ 4. brief
function viewBrief(m) {
  const st = S.st;
  const rows = filteredRows();
  if (!S.sel || !rows.find((r) => r.id === S.sel)) S.sel = rows[0]?.id;
  const cnt = (f) => st.rows.filter((r) => f === "all" || (f === "sheet" ? isSheet(r) : !isSheet(r) && r.origin === f)).length;
  const acc = st.rows.filter((r) => ["accepted", "edited"].includes(r.status)).length;
  const rej = st.rows.filter((r) => r.status === "rejected").length;
  const pend = st.rows.length - acc - rej;
  const issues = st.findings.filter((f) => f.status !== "pass");
  m.innerHTML = `<div class="view">
    <div class="view-head"><div><h1>Revision brief</h1>
      <p>One row per change: element, current value, new value, location, reason and source. Approve, edit or reject each row. <span class="kbd">J</span>/<span class="kbd">K</span> move · <span class="kbd">A</span> accept · <span class="kbd">E</span> edit · <span class="kbd">R</span> reject</p></div>
      <div class="actions"><button class="btn" id="acceptSafe">Accept all email & rule rows</button>
        <button class="btn primary" id="toApply" ${acc ? "" : "disabled"}>Apply ${acc} approved ⟶</button></div></div>
    <div class="row-flex" style="margin-bottom:12px">
      <div class="tabs">${[["all", "All"], ["requested", "Requested"], ["knock_on", "Knock-on"], ["ai_suggestion", "AI suggestions"], ["sheet", "Content sheet"]]
        .map(([f, l]) => `<button data-filter="${f}" class="${S.filter === f ? "on" : ""}">${l}<em>${cnt(f)}</em></button>`).join("")}</div>
      <span style="flex:1"></span>
      <span class="status accepted"><i></i>${acc} accepted</span><span class="status rejected"><i></i>${rej} rejected</span><span class="status pending"><i></i>${pend} pending</span>
    </div>
    <div class="brief">
      <div class="grid">
        <div class="card" style="overflow:hidden"><div style="max-height:calc(100vh - 330px);overflow:auto" id="tbl">
          <table class="rows"><thead><tr><th style="width:46px">#</th><th>Element · location</th><th>Current → new</th><th style="width:118px">Source</th><th style="width:92px">Decision</th></tr></thead>
          <tbody>${rows.map((r) => `<tr data-sel="${r.id}" class="${r.id === S.sel ? "sel" : ""} ${r.status}">
            <td class="rid">${r.id}${r.blocking ? `<div title="Blocks print until resolved" style="color:var(--bad)">●</div>` : ""}</td>
            <td><div class="el-name">${esc(r.element)}</div><div class="el-loc">${esc(r.location)}</div></td>
            <td class="cn"><span class="o">${esc(r.current)}</span><span class="n">${esc(r.new)}</span></td>
            <td><span class="chip ${isSheet(r) ? "sheet" : r.origin}">${isSheet(r) ? "Sheet sync" : ORIGIN_LABEL[r.origin]}</span><div class="tiny muted" style="margin-top:4px">${esc(r.source_kind.toUpperCase())}</div></td>
            <td><span class="status ${r.status}"><i></i>${r.status}</span></td></tr>`).join("")}</tbody></table></div></div>
        <div class="card"><div class="card-h"><div class="tabs">
            <button data-lower="keep" class="${S.lowerTab === "keep" ? "on" : ""}">Do not change<em>${st.keep.length}</em></button>
            <button data-lower="issues" class="${S.lowerTab === "issues" ? "on" : ""}">Existing issues noticed<em>${issues.length}</em></button></div></div>
          <div style="max-height:280px;overflow:auto">${S.lowerTab === "keep"
            ? st.keep.map((k) => `<div class="list-item"><b>${esc(k.element)}</b> <span class="muted small">· ${esc(k.location)}</span><div class="small">${esc(k.text)}</div>${k.note ? `<div class="tiny" style="color:var(--warn)">${esc(k.note)}</div>` : ""}</div>`).join("")
            : issues.map((f) => `<div class="list-item"><span class="chip ${f.status}">${f.status}</span> <b class="small">${esc(f.check)}</b><div class="small">${esc(f.message)}</div>${f.evidence ? `<div class="tiny muted">${esc(f.evidence)}</div>` : ""}</div>`).join("")}</div></div>
      </div>
      <div class="stick" id="insp"></div>
    </div></div>`;
  $$("[data-filter]").forEach((b) => (b.onclick = () => { S.filter = b.dataset.filter; render(); }));
  $$("[data-lower]").forEach((b) => (b.onclick = () => { S.lowerTab = b.dataset.lower; render(); }));
  $$("[data-sel]").forEach((tr) => (tr.onclick = () => { S.sel = tr.dataset.sel; S.editing = false; selectRow(); }));
  $("#acceptSafe").onclick = () => decide(st.rows.filter((r) => r.status === "pending" && r.origin !== "ai_suggestion" && r.confidence === "high").map((r) => r.id), "accepted");
  $("#toApply").onclick = () => go("apply");
  renderInspector();
}
function selectRow() {
  $$("[data-sel]").forEach((tr) => tr.classList.toggle("sel", tr.dataset.sel === S.sel));
  renderInspector();
  const tr = $(`[data-sel="${S.sel}"]`);
  tr?.scrollIntoView({ block: "nearest" });
}
function renderInspector() {
  const r = rowById(S.sel), host = $("#insp");
  if (!host) return;
  if (!r) { host.innerHTML = `<div class="card empty">Select a row</div>`; return; }
  const g = r.guidance;
  const chat = S.chat[r.id] || [];
  const qs = S.st.questions.filter((q) => q.affects.includes(r.id));
  host.innerHTML = `<div class="card inspector">
    <div class="card-h"><span class="rid">${r.id}</span><h3>${esc(r.element)}</h3>
      <span class="chip ${isSheet(r) ? "sheet" : r.origin}" style="margin-left:auto">${isSheet(r) ? "Sheet sync" : ORIGIN_LABEL[r.origin]}</span>
      ${r.blocking ? `<span class="chip fail">Blocks print</span>` : ""}</div>
    <div class="card-b grid" style="gap:14px">
      ${isSheet(r) ? "" : `<div id="mini"></div>`}
      <div class="oldnew" style="grid-template-columns:1fr;gap:4px"><span class="o">${esc(r.current)}</span>
        ${S.editing ? `<textarea class="input" id="editNew" rows="3">${esc(r.new)}</textarea>` : `<span class="n" style="font-size:15px">${esc(r.new)}</span>`}</div>
      <div class="decide">${S.editing
        ? `<button class="btn primary" id="saveEdit">Save edit</button><button class="btn ghost" id="cancelEdit">Cancel</button>`
        : `<button class="btn good" data-dec="accepted">✓ Accept <span class="kbd">A</span></button><button class="btn" id="edit">✎ Edit <span class="kbd">E</span></button>
           <button class="btn bad" data-dec="rejected">✕ Reject <span class="kbd">R</span></button>${r.status !== "pending" ? `<span class="status ${r.status}" style="margin-left:auto"><i></i>${r.status}</span>` : ""}`}</div>
      <dl class="kv"><dt>Location</dt><dd>${esc(r.location)}</dd><dt>Reason</dt><dd>${esc(r.reason)}</dd>
        <dt>Source</dt><dd>${r.source_kind === "email" ? `<div class="quote">“${esc(r.source_ref)}”</div>` : `<span class="chip outline">${esc(r.source_kind.toUpperCase())}</span> ${esc(r.source_ref)}`}</dd>
        <dt>Confidence</dt><dd>${esc(r.confidence)}${r.origin === "ai_suggestion" ? ` · <span style="color:var(--ai)">AI suggestion: check before accepting</span>` : ""}</dd>
        ${qs.length ? `<dt>Questions</dt><dd>${qs.map((q) => `<div class="small">${q.id}: ${esc(q.answer || "open")} <a href="#" data-goq>${q.answer ? "change" : "answer"}</a></div>`).join("")}</dd>` : ""}</dl>
      ${g ? `<div class="guide"><h4>Designer instruction</h4><div style="font-weight:600;margin-bottom:8px">${esc(g.instruction)}</div>
        <dl class="kv"><dt>Typography</dt><dd>${esc(g.typography)}</dd><dt>Placement</dt><dd>${esc(g.placement)}</dd>
        <dt>Keep clear</dt><dd>${esc(g.keep_clear)}</dd><dt>Check after</dt><dd>${esc(g.check_after)}</dd>${g.cite ? `<dt>Rule</dt><dd class="mono">${esc(g.cite)}</dd>` : ""}</dl></div>` : ""}
      <div><div class="small" style="font-weight:700;margin-bottom:6px">Ask about this row</div>
        <div class="chat">${chat.map((c) => `<div class="msg ${c.u ? "u" : "a"}">${esc(c.t)}${c.cites?.length ? `<div class="cites">${c.cites.map((x) => `<span class="chip outline mono">${esc(x)}</span>`).join("")}</div>` : ""}</div>`).join("")}</div>
        <div class="suggest" style="margin:8px 0">${["Why is this needed?", "What happens if we skip it?", "What does the designer need from us?"].map((s) => `<button data-ask="${s}">${s}</button>`).join("")}</div>
        <input class="input" id="askIn" placeholder="Ask anything about this change…" style="padding:8px 10px"></div>
    </div></div>`;
  if (!isSheet(r)) {
    const v = new Viewer($("#mini"), { id: "mini", src: src("v1"), height: 250, maxZoom: 2.2, onPick: (row) => { if (row) { S.sel = row; selectRow(); } } });
    const b = rowRect(r);
    v.overlay(pinsSvg(S.st.rows.filter((x) => x.status !== "rejected" && !isSheet(x))) + hlSvg(b));
    setTimeout(() => v.zoomTo(b, 0.3), 30);
  }
  $$("[data-dec]", host).forEach((b) => (b.onclick = () => decide([r.id], b.dataset.dec, true)));
  $("#edit", host)?.addEventListener("click", () => { S.editing = true; renderInspector(); $("#editNew")?.focus(); });
  $("#cancelEdit", host)?.addEventListener("click", () => { S.editing = false; renderInspector(); });
  $("#saveEdit", host)?.addEventListener("click", () => decide([r.id], "edited", true, $("#editNew").value));
  $$("[data-goq]", host).forEach((a) => (a.onclick = (e) => { e.preventDefault(); go("questions"); }));
  $$("[data-ask]", host).forEach((b) => (b.onclick = () => askRow(r.id, b.dataset.ask)));
  $("#askIn", host).addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.value.trim()) askRow(r.id, e.target.value.trim()); });
}
async function decide(ids, status, advance = false, newValue = null) {
  if (!ids.length) return toast("Nothing to accept.");
  try {
    S.st = await api(`/api/session/${S.st.sid}/decide`, { method: "POST", json: { row_ids: ids, status, new: newValue } });
    S.editing = false;
    if (advance) {
      const rows = filteredRows();
      const i = rows.findIndex((r) => r.id === S.sel);
      const next = rows.slice(i + 1).find((r) => r.status === "pending");
      if (next) S.sel = next.id;
    }
    if (ids.length > 1) toast(`${ids.length} rows accepted`);
    const y = $("#tbl")?.scrollTop; render(); if ($("#tbl")) $("#tbl").scrollTop = y;
    selectRow();
  } catch (e) { toast(e.message, true); }
}
async function askRow(id, q) {
  S.chat[id] = [...(S.chat[id] || []), { u: true, t: q }, { t: "Thinking…" }];
  renderInspector();
  try {
    const res = await api(`/api/session/${S.st.sid}/ask`, { method: "POST", json: { row_id: id, question: q } });
    S.chat[id].pop();
    S.chat[id].push({ t: res.answer.answer, cites: res.answer.cites });
    S.st.llm = res.llm;
  } catch (e) { S.chat[id].pop(); S.chat[id].push({ t: e.message }); }
  renderChrome(); renderInspector();
}

// ------------------------------------------------------------------ 5. apply
function viewApply(m) {
  const st = S.st;
  const acc = st.rows.filter((r) => ["accepted", "edited"].includes(r.status));
  if (!st.applied) {
    m.innerHTML = `<div class="view"><div class="view-head"><div><h1>Apply & verify</h1>
      <p>Approved rows are written into a draft v2 of the artwork. Text is set in the pack's own embedded fonts with a fit solver; old content is removed by editing only the PDF operators inside each change, so nothing else on the file moves. Then the draft is re-read and checked.</p></div></div>
      <div class="card" style="padding:28px;display:grid;grid-template-columns:1fr auto;gap:20px;align-items:center">
        <div><div style="font-size:18px;font-weight:700">${acc.length} approved rows ready</div>
          <div class="muted">${acc.filter((r) => ["replace_text", "replace_in_paragraph", "clear_area"].includes(r.apply_mode)).length} edit the artwork ·
          ${acc.filter((r) => r.apply_mode === "note_only").length} become marked designer notes · ${acc.filter(isSheet).length} update the content sheet</div></div>
        <button class="btn primary big" id="doApply" ${acc.length ? "" : "disabled"}>Apply and verify ⟶</button></div></div>`;
    $("#doApply").onclick = doApply;
    return;
  }
  const rep = st.report;
  const rows = st.rows.filter((r) => ["accepted", "edited"].includes(r.status) && !isSheet(r));
  const vmap = Object.fromEntries(rep.rows.map((x) => [x.row_id, x]));
  const unexpected = rep.diff.filter((d) => !d.expected);
  const n = (s) => rep.rows.filter((x) => x.status === s).length;
  m.innerHTML = `<div class="view">
    <div class="view-head"><div><h1>Draft v2, verified</h1>
      <p>Drag the handle to compare before and after. Pins show each change, coloured by its verification result. Switch to Pixel diff to see every changed pixel; each changed region must belong to an approved row.</p></div>
      <div class="actions"><button class="btn" id="reapply">Re-apply</button><button class="btn primary" data-go="launch">Launch check ⟶</button></div></div>
    <div class="stat-line card" style="padding:12px 16px;margin-bottom:14px">
      <span><span class="chip verified">${n("verified")}</span> verified</span><span><span class="chip needs_designer">${n("needs_designer")}</span> need the designer</span>
      <span><span class="chip failed">${n("failed")}</span> failed</span>
      <span>Changed regions: <b>${rep.diff.length}</b>, all inside approved rows: <b style="color:${unexpected.length ? "var(--bad)" : "var(--good)"}">${unexpected.length ? "no, " + unexpected.length + " unexpected" : "yes"}</b></span>
      <span>PDF operators removed: <b>${(rep.removed.text || 0) + (rep.removed.paths || 0) + (rep.removed.forms || 0)}</b> · all other bytes untouched</span>
    </div>
    <div class="two">
      <div id="vA"></div>
      <div class="card"><div class="card-h"><h3>Verification on the new PDF</h3></div>
        <div style="max-height:600px;overflow:auto">${rows.map((r) => { const v = vmap[r.id] || { status: "marked", checks: [] }; const ap = rep.apply[r.id];
          return `<div class="vrow" data-vrow="${r.id}"><span class="rid">${r.id}</span><div><b>${esc(r.element)}</b>
            ${ap?.note ? `<div class="tiny muted">${esc(ap.note)}</div>` : ""}<ul>${v.checks.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>
            <span class="chip ${v.status}">${v.status.replace("_", " ")}</span></div>`; }).join("")}</div></div>
    </div></div>`;
  const tools = `<div class="grp"><button data-layer="after" class="${S.layer === "after" ? "on" : ""}">Before | After</button><button data-layer="diff" class="${S.layer === "diff" ? "on" : ""}">Pixel diff</button></div>`;
  const legend = `<span><i style="background:#11865a"></i>Verified</span><span><i style="background:#b86e00"></i>Needs designer</span><span><i style="background:#cf3b3b"></i>Failed</span><span><i style="background:#6e6a85"></i>Designer note</span>`;
  const isDiff = S.layer === "diff";
  const v = new Viewer($("#vA"), { id: "apply", mode: isDiff ? "single" : "compare", src: isDiff ? src("diff") : src("v1"), src2: isDiff ? null : src("v2"), height: 640, tools, legend,
    onPick: (row) => row && toast(`${row}: ${rowById(row)?.element}`) });
  const prev = S.layer; S.layer = "after";
  v.overlay(pinsSvg(rows, (r) => VCOL[vmap[r.id]?.status || "marked"]) + unexpected.map((d) => `<rect x="${d.bbox[0]}" y="${d.bbox[1]}" width="${d.bbox[2] - d.bbox[0]}" height="${d.bbox[3] - d.bbox[1]}" fill="none" stroke="#cf3b3b" stroke-width="2" vector-effect="non-scaling-stroke"/>`).join(""));
  S.layer = prev;
  $$("[data-layer]").forEach((b) => (b.onclick = () => { S.layer = b.dataset.layer; render(); }));
  $$("[data-vrow]").forEach((d) => (d.onclick = () => { S.layer = "after"; const r = rowById(d.dataset.vrow); v.zoomTo(rowRect(r), 0.45); }));
  $("#reapply").onclick = doApply;
}
async function doApply() {
  const ov = document.createElement("div");
  ov.className = "loading";
  const steps = ["Removing old content operator by operator", "Typesetting in the embedded fonts", "Re-reading the draft PDF", "Pixel diff and containment", "Barcode, type size and contrast checks", "FDA and GS1 rules on the draft"];
  ov.innerHTML = `<div class="box"><h3>Applying and verifying</h3><div class="ticks">${steps.map((s) => `<div><i></i>${s}</div>`).join("")}</div></div>`;
  document.body.append(ov);
  let i = 0;
  const tick = () => $$(".ticks div", ov).forEach((x, k) => (x.className = k < i ? "ok" : k === i ? "on" : ""));
  tick();
  const timer = setInterval(() => { if (i < steps.length - 1) { i++; tick(); } }, 550);
  try {
    S.st = await api(`/api/session/${S.st.sid}/apply`, { method: "POST" });
    S.renderTick = Date.now(); S.layer = "after"; S.compare = 55;
    i = steps.length; tick(); await new Promise((r) => setTimeout(r, 300));
    render();
  } catch (e) { toast(e.message, true); }
  finally { clearInterval(timer); ov.remove(); }
}

// ------------------------------------------------------------------ 6. launch
function viewLaunch(m) {
  const st = S.st, rep = st.report, v = rep.verdict;
  const vmap = Object.fromEntries(rep.rows.map((x) => [x.row_id, x]));
  const blockers = [], warns = [], passed = [];
  st.rows.filter((r) => ["accepted", "edited"].includes(r.status) && r.blocking).forEach((r) =>
    blockers.push({ group: "Waiting for input", check: r.element, message: r.new, evidence: r.reason, el: r.element_ids, row: r.id }));
  rep.rows.forEach((x) => {
    const r = rowById(x.row_id);
    if (x.status === "failed") blockers.push({ group: "Change did not apply", check: r.element, message: x.checks.join("; "), el: r.element_ids, row: r.id });
    if (x.status === "needs_designer") warns.push({ key: "row:" + x.row_id, check: `${x.row_id} · ${r.element}`, message: x.checks.filter((c) => /font|reduced|crease|Touches|ring/.test(c)).join("; "), el: r.element_ids, row: r.id });
  });
  rep.diff.filter((d) => !d.expected).forEach((d) => blockers.push({ group: "Unexpected change", check: "Pixel containment", message: "Changed pixels outside every approved row", rect: d.bbox }));
  [...rep.after, ...rep.cv].forEach((f) => {
    const item = { group: f.cite?.includes("CFR") || f.cite?.includes("FALCPA") ? "Regulatory" : "Consistency", check: f.check, message: f.message, evidence: f.evidence, cite: f.cite, el: f.element_ids, key: "f:" + f.check + f.message };
    if (f.status === "fail") blockers.push(item); else if (f.status === "review") warns.push(item); else passed.push(item);
  });
  const groups = [...new Set(blockers.map((b) => b.group))];
  const card = (f, kind) => `<div class="finding" data-fx='${esc(JSON.stringify({ el: f.el || [], rect: f.rect || null }))}'>
    <div class="ft"><span class="chip ${kind}">${esc(f.check)}</span>${f.cite ? `<span class="cite">${esc(f.cite)}</span>` : ""}</div>
    <div class="m">${esc(f.message)}</div>${f.evidence ? `<div class="ev">${esc(f.evidence)}</div>` : ""}
    ${kind === "review" ? `<label class="signoff" onclick="event.stopPropagation()"><input type="checkbox" data-sign="${esc(f.key)}" ${S.signed[f.key] ? "checked" : ""}> Reviewed and accepted by a person</label>` : ""}</div>`;
  const signedN = warns.filter((w) => S.signed[w.key]).length;
  const icon = { blocked: "⛔", warnings: "⚠", ready: "✓" }[v.status];
  m.innerHTML = `<div class="view">
    <div class="verdict ${v.status}"><div class="icon" style="font-size:26px">${icon}</div>
      <div><h2>${esc(v.headline)}</h2><p>${blockers.length ? `${blockers.length} blocking item${blockers.length > 1 ? "s" : ""}${st.mode === "validate" ? " found on this artwork. Click any item to see it on the proof." : ", mostly issues already on the current artwork plus inputs still to come (new GTIN, nutrition values)."}` : "No blocking items."}
        ${warns.length ? ` ${signedN}/${warns.length} warnings signed off.` : ""}</p></div>
      <div class="counts"><div><b style="color:var(--bad)">${blockers.length}</b><span>blocking</span></div><div><b style="color:var(--warn)">${warns.length}</b><span>sign-off</span></div><div><b style="color:var(--good)">${passed.length}</b><span>passed</span></div></div></div>
    ${st.mode === "validate" ? `<div class="row-flex" style="margin-bottom:14px;gap:10px"><button class="btn" data-go="understand">See what was read</button>
      <span class="muted small">${esc(st.input?.note || "")}</span></div>` : ""}
    <div class="grid ${st.mode === "validate" ? "hidden" : ""}" style="grid-template-columns:1fr 1fr;margin-bottom:16px">
      <div class="card"><div class="card-h"><h3>Fixed by this revision</h3><span class="chip pass">${rep.resolved.length}</span></div>
        ${rep.resolved.map((x) => `<div class="list-item">✓ ${esc(x)}</div>`).join("") || `<div class="empty">None</div>`}</div>
      <div class="card"><div class="card-h"><h3>New issues introduced</h3><span class="chip ${rep.new_issues.length ? "fail" : "pass"}">${rep.new_issues.length}</span></div>
        ${rep.new_issues.map((x) => `<div class="list-item">✕ ${esc(x)}</div>`).join("") || `<div class="empty">None. The revision made nothing worse.</div>`}</div>
    </div>
    <div class="cols3">
      <div class="card"><div class="card-h"><h3>Blocking</h3><span class="chip fail">${blockers.length}</span></div>
        ${groups.map((g) => `<div style="padding:8px 14px 2px;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)">${esc(g)}</div>${blockers.filter((b) => b.group === g).map((b) => card(b, "fail")).join("")}`).join("")}</div>
      <div class="card"><div class="card-h"><h3>Needs a person's sign-off</h3><span class="chip review">${warns.length}</span></div>${warns.map((w) => card(w, "review")).join("") || `<div class="empty">None</div>`}</div>
      <div class="card"><div class="card-h"><h3>Passed</h3><span class="chip pass">${passed.length}</span></div>${passed.map((p) => card(p, "pass")).join("")}</div>
    </div></div>`;
  $$("[data-sign]").forEach((c) => (c.onchange = () => { c.checked ? (S.signed[c.dataset.sign] = new Date().toISOString()) : delete S.signed[c.dataset.sign]; renderChrome(); viewLaunch(m); }));
  $$("[data-fx]").forEach((d) => (d.onclick = () => showOnArtwork(JSON.parse(d.dataset.fx))));
}
function showOnArtwork({ el, rect }) {
  const boxes = (el || []).map(elById).filter(Boolean).map((e) => e.bbox);
  if (rect) boxes.push(rect);
  if (!boxes.length) return toast("This check has no single location on the artwork.");
  const b = [Math.min(...boxes.map((x) => x[0])), Math.min(...boxes.map((x) => x[1])), Math.max(...boxes.map((x) => x[2])), Math.max(...boxes.map((x) => x[3]))];
  const mdl = document.createElement("div");
  mdl.className = "modal";
  mdl.innerHTML = `<div class="box"><div class="card-h"><h3>Evidence on the artwork</h3><button class="btn ghost" style="margin-left:auto">Close ✕</button></div><div id="mv"></div></div>`;
  document.body.append(mdl);
  mdl.onclick = (e) => { if (e.target === mdl || e.target.closest("button")) mdl.remove(); };
  const v = new Viewer($("#mv", mdl), { id: "modal", src: src(S.st.mode === "validate" ? "v1" : "v2"), height: Math.min(700, window.innerHeight * 0.8) });
  v.overlay(boxes.map(hlSvg).join(""));
  setTimeout(() => v.zoomTo(b, 0.5), 50);
}

// ------------------------------------------------------------------ 7. export
function viewExport(m) {
  const st = S.st;
  const ext = (f) => f.split(".").pop().toUpperCase();
  const t = st.llm.totals;
  m.innerHTML = `<div class="view"><div class="view-head"><div><h1>Designer pack</h1>
    <p>Everything the agency needs, plus the audit trail: every row's source, every answer, every AI call and every check.</p></div></div>
    <div class="downloads">${st.downloads.map((d) => `<a class="card dl" href="/api/session/${st.sid}/download/${d.file}"><div class="ic">${ext(d.file)}</div>
      <div><div style="font-weight:700">${esc(d.label)}</div><div class="muted tiny mono">${esc(d.file)}</div></div></a>`).join("")}</div>
    <div class="card" style="margin-top:18px"><div class="card-h"><h3>How AI was used</h3><span class="muted small" style="margin-left:auto">${t.calls} calls · ${(t.input_tokens + t.output_tokens).toLocaleString()} tokens · ${fmt$(t.cost_usd)}</span></div>
      <table class="rows"><thead><tr><th>Task</th><th>Model</th><th>Tokens in / out</th><th>Cost</th><th>What code did with the answer</th></tr></thead>
      <tbody>${st.llm.log.map((l) => `<tr><td><b>${esc(l.task.replace("_", " "))}</b></td><td class="mono">${esc(l.provider)}${l.model !== "mock" ? " · " + esc(l.model) : ""}</td>
        <td class="mono">${l.input_tokens} / ${l.output_tokens}</td><td class="mono">${fmt$(l.cost_usd)}</td><td class="small">${esc(l.note)}</td></tr>`).join("")}</tbody></table></div></div>`;
}

// ------------------------------------------------------------------ global events
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-go]");
  if (g) go(g.dataset.go);
  const a = e.target.closest('.nav a[href^="#"]');
  if (a) { e.preventDefault(); if (S.page !== "home") location.hash = "#/"; setTimeout(() => $(a.getAttribute("href"))?.scrollIntoView({ behavior: "smooth" }), 50); }
  if (e.target.closest(".brand")) { location.hash = "#/"; }
});
document.addEventListener("keydown", (e) => {
  if (S.step !== "brief" || ["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
  const rows = filteredRows();
  const i = rows.findIndex((r) => r.id === S.sel);
  if (e.key === "j" || e.key === "ArrowDown") { S.sel = rows[Math.min(rows.length - 1, i + 1)]?.id; S.editing = false; selectRow(); e.preventDefault(); }
  else if (e.key === "k" || e.key === "ArrowUp") { S.sel = rows[Math.max(0, i - 1)]?.id; S.editing = false; selectRow(); e.preventDefault(); }
  else if (e.key === "a") decide([S.sel], "accepted", true);
  else if (e.key === "r") decide([S.sel], "rejected", true);
  else if (e.key === "e") { S.editing = true; renderInspector(); $("#editNew")?.focus(); e.preventDefault(); }
});

(async function init() {
  try {
    [S.health, S.samples, S.products] = await Promise.all([api("/api/health"), api("/api/samples"), api("/api/sample-products").catch(() => [])]);
    S.packs = await api("/api/sample-packs").catch(() => []);
    S.sample = S.samples[0]?.id;
    const p = new URLSearchParams(location.search).get("passcode");
    if (p) { localStorage.setItem("bl_passcode", p); history.replaceState(null, "", location.pathname); }
  } catch (e) { toast(e.message, true); }
  route();
  render();
})();
