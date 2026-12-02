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
};
const ORIGIN_LABEL = { requested: "Requested", knock_on: "Knock-on", ai_suggestion: "AI suggestion" };
const S = {
  st: null, step: "inputs", sel: null, filter: "all", samples: [], sample: null, files: { artwork: null, sheet: null },
  health: null, chat: {}, vt: {}, signed: {}, editing: false, compare: 55, layer: "after", busy: false, lowerTab: "keep",
};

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
  $("#project").innerHTML = st ? `${esc(st.title)} <span>· ${esc((st.changes || []).length)} requested changes</span>` : `<span>New revision</span>`;
  const h = S.health;
  const label = st?.provider?.label || h?.label || "";
  const demo = (st?.provider?.provider || h?.provider) === "mock";
  $("#providerPill").className = "pill " + (demo ? "demo" : "live");
  $("#providerPill").innerHTML = `<i class="dot"></i>${demo ? "Demo mode · recorded AI responses" : esc(label) + " · live"}`;
  const v = st?.report?.verdict;
  $("#verdictPill").innerHTML = v ? `<span class="chip ${v.status}" style="font-size:12px;padding:4px 10px">${v.status === "blocked" ? "Not ready to print" : v.status === "warnings" ? "Needs sign-off" : "Ready to print"}</span>` : "";
  const enabled = (id) => id === "inputs" || (st && (["launch", "export"].includes(id) ? st.applied : true));
  const done = (id) => st && ({ inputs: true, understand: true, questions: st.progress.answered >= st.progress.questions && st.progress.questions > 0,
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
  if (!S.st && step !== "inputs") return;
  if (["launch", "export"].includes(step) && !S.st.applied) return toast("Apply the approved changes first.");
  S.step = step; S.editing = false;
  render();
  $("#main").scrollTo({ top: 0 });
}
function render() {
  renderChrome();
  const v = { inputs: viewInputs, understand: viewUnderstand, questions: viewQuestions, brief: viewBrief, apply: viewApply, launch: viewLaunch, export: viewExport }[S.step];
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

async function analyse() {
  const email = $("#email").value.trim();
  if (!email) return toast("Paste the change email first.", true);
  const steps = ["Reading vector text, fonts and layers", "Detecting dieline panels and hidden text", "Locating certification marks (vision)",
    "Extracting requested changes from the email", "Tracing knock-on changes (rules + LLM)", "Measuring fit and writing designer guidance"];
  const ov = document.createElement("div");
  ov.className = "loading";
  ov.innerHTML = `<div class="box"><h3>Analysing the change</h3><div class="ticks">${steps.map((s) => `<div><i></i>${s}</div>`).join("")}</div></div>`;
  document.body.append(ov);
  let i = 0;
  const tick = () => { const d = $$(".ticks div", ov); d.forEach((x, k) => { x.className = k < i ? "ok" : k === i ? "on" : ""; }); };
  tick();
  const timer = setInterval(() => { if (i < steps.length - 1) { i++; tick(); } }, 650);
  try {
    const f = new FormData();
    f.append("email", email);
    if (S.files.artwork) f.append("artwork", S.files.artwork);
    if (S.files.sheet) f.append("sheet", S.files.sheet);
    const st = await api("/api/session", { method: "POST", form: f });
    i = steps.length; tick();
    await new Promise((r) => setTimeout(r, 350));
    S.st = st; S.vt = {}; S.chat = {}; S.signed = {}; S.sel = null;
    go("understand");
  } catch (e) { toast(e.message, true); }
  finally { clearInterval(timer); ov.remove(); }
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
      <p>Text comes from the PDF's vector content, not OCR: exact characters, fonts, sizes, colours and drawing order. Dieline guides are filtered by layer, panels come from the cut and crease lines, and logos are located by vision.</p></div>
      <div class="actions"><button class="btn primary" data-go="questions">Answer ${st.progress.questions - st.progress.answered} questions ⟶</button></div></div>
    <div class="two">
      <div id="vU"></div>
      <div class="grid">
        <div class="tiles">
          <div class="tile"><b>${mainPanels.length}</b><span>panels from dieline</span></div>
          <div class="tile"><b>${visible.length}</b><span>printed elements</span></div>
          <div class="tile" style="${hidden.length ? "border-color:#f3c3c3" : ""}"><b style="color:${hidden.length ? "var(--bad)" : "inherit"}">${hidden.length}</b><span>hidden text blocks</span></div>
          <div class="tile"><b>${marks.length}</b><span>marks found by vision</span></div>
        </div>
        <div class="card"><div class="card-h"><h3>Requested in the email</h3><span class="chip outline">${st.changes.length}</span>
          <span class="muted tiny" style="margin-left:auto">${st.changes.filter((c) => c.quote_verified).length}/${st.changes.length} quotes verified in the email</span></div>
          ${st.changes.map((c) => `<div class="change"><div class="ft"><span class="chip requested">${typeLabel[c.type] || c.type}</span>
            ${c.quote_verified ? `<span class="chip pass">✓ quote found</span>` : `<span class="chip review">quote not found: check</span>`}</div>
            ${c.old_text || c.new_text ? `<div class="oldnew"><span class="o">${esc(c.old_text || "—")}</span><span class="muted">→</span><span class="n">${esc(c.new_text || "(leave empty)")}</span></div>` : ""}
            <div class="quote">“${esc(c.quote)}”</div></div>`).join("")}
        </div>
        ${st.notes.length ? `<div class="card"><div class="card-h"><h3>What the email doesn't say</h3></div><div class="card-b" style="padding-top:8px">
          ${st.notes.map((n) => `<div class="list-item" style="padding-left:0">• ${esc(n)}</div>`).join("")}</div></div>` : ""}
        ${hidden.length ? `<div class="card" style="border-color:#f3c3c3"><div class="card-h"><h3>Hidden text found</h3><span class="chip fail">${hidden.length}</span></div>
          <div class="card-b small">${hidden.map((e) => `<div data-focus="${e.id}" style="cursor:pointer;margin-bottom:6px">“${esc(e.text.slice(0, 90))}” <span class="muted">· ${esc(e.location)}</span></div>`).join("")}
          <div class="muted tiny">Present in the file but covered by an opaque shape drawn later. OCR would miss it; plain text extraction would report it as visible copy.</div></div></div>` : ""}
      </div></div></div>`;
  const legend = `<span><i style="background:#2a66d9"></i>Ingredients</span><span><i style="background:#0e7490"></i>Nutrition</span><span><i style="background:#c026d3"></i>Claims</span><span><i style="background:#11865a"></i>Marks (vision)</span><span><i style="background:#cf3b3b"></i>Hidden</span>`;
  const v = new Viewer($("#vU"), { id: "u", src: src("v1"), height: 660, legend, onPick: (_, el) => el && focusEl(v, el) });
  v.overlay(panelsSvg() + elementsSvg());
  $$("[data-focus]").forEach((d) => (d.onclick = () => focusEl(v, d.dataset.focus)));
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
      <div><h2>${esc(v.headline)}</h2><p>${blockers.length ? `${blockers.length} blocking item${blockers.length > 1 ? "s" : ""}, mostly issues already on the current artwork plus inputs still to come (new GTIN, nutrition values).` : "No blocking items."}
        ${warns.length ? ` ${signedN}/${warns.length} warnings signed off.` : ""}</p></div>
      <div class="counts"><div><b style="color:var(--bad)">${blockers.length}</b><span>blocking</span></div><div><b style="color:var(--warn)">${warns.length}</b><span>sign-off</span></div><div><b style="color:var(--good)">${passed.length}</b><span>passed</span></div></div></div>
    <div class="grid" style="grid-template-columns:1fr 1fr;margin-bottom:16px">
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
  mdl.innerHTML = `<div class="box"><div class="card-h"><h3>Evidence on the draft v2</h3><button class="btn ghost" style="margin-left:auto">Close ✕</button></div><div id="mv"></div></div>`;
  document.body.append(mdl);
  mdl.onclick = (e) => { if (e.target === mdl || e.target.closest("button")) mdl.remove(); };
  const v = new Viewer($("#mv", mdl), { id: "modal", src: src("v2"), height: Math.min(700, window.innerHeight * 0.8) });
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
    [S.health, S.samples] = await Promise.all([api("/api/health"), api("/api/samples")]);
    S.sample = S.samples[0]?.id;
    const p = new URLSearchParams(location.search).get("passcode");
    if (p) { localStorage.setItem("bl_passcode", p); history.replaceState(null, "", location.pathname); }
  } catch (e) { toast(e.message, true); }
  render();
})();
