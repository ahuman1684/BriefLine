# BriefLine

**From a packaging change email to a verified, print-checked revision.**
Esko AIForge 2026 · Problem 1 (Artwork Change Request → Revision Brief), with Problem 2's launch checks built in.

BriefLine reads the current artwork PDF and a change email. It then:

- works out every element on the pack that must change, including what the email doesn't mention;
- asks the user only what it cannot know;
- produces the revision brief, with accept / edit / reject on every row;
- applies the approved changes to the artwork in the pack's own fonts;
- re-reads the draft and runs a launch-readiness check before anything goes to print.

## A staged harness, not one big prompt

A single prompt that reads the email, finds the elements and decides the knock-ons fails in ways nobody can
see. BriefLine splits the work into narrow steps. Each step has one job: code where code can do it, one focused
model call where it cannot, and a code check after every model answer. The web app shows every step live while
it runs (status, time, model calls, what it found) and keeps the trace in the workspace as an audit.

| Step | Who | What it does | Check after it |
|---|---|---|---|
| Read | code | Vector text, fonts, layers, panels; OCR or vision for images | — |
| Product type | code | Picks the rule pack from the pack and the sheet | evidence shown, user can override |
| Plan | AI | Splits the request into atomic asks with verbatim quotes | every quote must be in the request |
| Extract | AI | Typed changes with old/new values, with the asks as a checklist | quotes verified; rule backstop for quantities and recipes |
| Coverage | code + AI | Every ask must be served by a change; a focused call repairs each gap | re-audited after repair; gaps shown to the user |
| Ground | code + AI | Search ranks candidate elements; the model only picks among them | id must be a candidate; copied text must be printed there |
| Rules | code | Knock-ons with citations for the product type | — |
| Critics | AI ×2 | Regulatory critic and consistency critic, separate briefs | ids and cells must exist; no repeats of rule rows or each other |
| Judge | AI | Keeps only suggestions the artwork supports | code drops empty or placeholder suggestions first |
| Fit, guidance | code + AI | Dry-run in the pack's fonts, then designer instructions | — |

This follows the prompt-chaining and evaluator patterns in Anthropic's
[Building effective agents](https://www.anthropic.com/research/building-effective-agents), and
retrieve-then-select for linking to known elements (as in LLM entity-linking work). `BRIEFLINE_HARNESS=single`
runs the old one-call path so both can be measured on the same answer keys.

## Inputs in any form

- **Artwork:** PDF (2–4 pages imposed on one sheet), Illustrator saved PDF-compatible, SVG (kept vector), PNG,
  JPG, WEBP, TIFF (multi-page: first page). EPS and native files get a message saying how to export them.
- **Change request:** typed text, an e-mail file (.eml; quoted history is dropped and its attachments become the
  artwork and the content sheet), Outlook .msg (optional reader), Word .docx, PDF or HTML briefs.
- **Content sheet:** Excel with label/value pairs or a header-row table, CSV (any delimiter), JSON (nested keys
  flattened). Every value keeps its reference for the audit.

## Any packaging, not just food

The engine (reading the dieline, finding knock-ons, editing in the embedded fonts, verifying) is the same for
every carton, box or label. The **product type** picks the rulebook. It is detected from the printed copy and
the content sheet, with the evidence shown, and the user can override it in the composer or in the workspace.

| Product type | Rule pack (US) | Examples of what it catches |
|---|---|---|
| Food & beverage | 21 CFR 101, FALCPA, USDA organic, GS1 | %DV and calories, servings × size, allergens, "no added sugar" vs ingredients |
| Cosmetics & fragrance | 21 CFR 701 / 740, MoCRA, GS1 | mL vs fl oz arithmetic, missing adverse-event contact, flammability warning for alcohol-based products |
| Pharmaceutical | 21 CFR 201 / 207.35, DSCSA, GS1 | NDC format and consistency on every panel, UPC that encodes the NDC, Rx only, lot/expiry, strength on every panel, OTC inactive-ingredient order |
| Dietary supplements | 21 CFR 101.36 / 101.93, 21 U.S.C. 379aa-1 | Supplement Facts, "dietary supplement" identity, adverse-event contact, FDA disclaimer for structure/function claims |
| Household chemicals | FHSA 16 CFR 1500, FIFRA 40 CFR 156 | signal word, "Keep out of reach of children", first aid, EPA Reg. No. for germ-kill claims |
| General merchandise | 19 CFR 134, FTC, GS1 | country of origin, GTIN check digits, style and colour consistent across panels and with the product sheet |

Conditional rules apply to any pack when their trigger is printed: button or coin batteries (16 CFR 1263),
wireless devices (FCC), toys for small children (choking hazard, CPSIA tracking label), Prop 65, aerosols,
germ-kill claims (EPA registration), "recyclable" (FTC Green Guides), "Made in USA" (16 CFR 323) and textile
fibre content (16 CFR 303).

Knock-ons follow the category. A new strength changes every panel that states it, plus the NDC product code
and the GTIN. A new pack count keeps the blister layout adding up (3 × 10 → 9 × 10). A new colourway changes the
end label and the side panel, syncs the product sheet and raises a new-GTIN question.

Five sample packs with fictional brands and planted errors ship with the app (`samples/categories`, built by
`scripts/make_category_samples.py`): an eau de parfum carton, a running-shoe box, an Rx tablet carton, a children's
light-up toy box and a disinfecting spray label.

## Two ways to use it

The homepage has one composer with two modes:

- **Revise artwork.** Upload the current artwork and, optionally, its content sheet, then describe the change the way you'd email it. You get questions, a revision brief with accept/edit/reject, a draft v2 PDF, and a launch check of the draft.
- **Validate artwork.** Upload an artwork and its approved content workbook. No prompt is needed. You get a launch check with every finding explained and numbered on the proof, plus a PDF report.

Supported inputs:

- **Vector PDFs** are read exactly. 2–4 page proofs are laid side by side on one sheet so every panel is checked together.
- **Images** (PNG, JPG, WEBP, TIFF) are read with Tesseract OCR. Edits on images are applied as patches and flagged for the designer. On photos, anything the OCR could not read goes to a person, never to a false "ready".
- **Content sheets** in the Dancing Fish format, or approved-content workbooks with Product Info, Ingredients & Allergens, Nutrition and Claims & Storage tabs.

The gallery includes ten products from the Esko AIForge 500-product benchmark: PASS, REVIEW and eight failure types.

## Esko AIForge 500-product benchmark (validation)

Run `python -m eval.benchmark.run_benchmark /path/to/esko_aiforge_benchmark_500`. The predictions are scored with the benchmark's own evaluator.

| Split | Status accuracy | Finding F1 | False alarms on PASS |
|---|---|---|---|
| Train (350) | 100% | 99.9% | 0% |
| Validation (75) | 100% | 100% | 0% |
| Test (75) | 100% | 100% | 0% |

- No LLM is involved, and all 500 products run in under 2 seconds.
- The benchmark uses clean synthetic vector text and checks consistency against the approved content, not legal compliance.
- The single missed finding (AF-0086) is listed in the ground truth both as a value mismatch and as a missing nutrient.

## What it does on the sample

The email names 5 changes. BriefLine produces 26 brief rows and 13 questions. Some of the rows the email never asks for:

- **Net weight.** It becomes `NET WT 21.2 OZ (1 LB 5.2 OZ) 600g`, as US rules require (21 CFR 101.105). The front panel also needs a net weight and has none today.
- **Servings.** Servings become *About 7* (600 g ÷ 85 g). The current 8 was already wrong: 8 × 85 = 680 g.
- **Sunflower oil.** The oil swap leaves **Sunflower Seeds** alone, and that item is listed explicitly as "similar wording, not changed".
- **Vegan claims.** Replacing honey makes the vegan claims true, so they are kept, with a check that the certification covers the new recipe.
- **"No added sugar".** The claim is still illegal with date syrup (21 CFR 101.60(c)(2)), so the badge is removed.
- **Barcode.** The old barcode is removed and a marked placeholder is left in its place, because a net-content change needs a new GTIN under GS1 rules.
- **Conflicts.** Honey is 1% on the artwork but 9% in the content sheet. The tool asks which is right.
- **Recipe effects.** New nutrition values are required, and the printed values are never scaled with the pack size. The carton-size question is raised. The content sheet is kept in sync.

The draft v2 PDF is then re-read and checked:

- **Rows verified:** 4 verified, 4 flagged for the designer, 0 failed.
- **Pixel containment:** every changed pixel lies inside an approved change.
- **Launch-check fixes:** five issues already on the pack are fixed by the revision (servings maths, vegan conflict, ounces, and so on).
- **Launch-check blockers:**
  - the new GTIN and the nutrition values are still to come;
  - issues already on the artwork remain: every %DV figure is wrong, calories are 166 where the macros add up to 535, tree nuts appear only as "may contain", and the ingredient text is 1.19 mm against the 1.59 mm minimum.

## How it works

```mermaid
flowchart TD
    %% ---------- Inputs ----------
    E["📧 <b>Email</b>"]
    P["📄 <b>Artwork PDF</b>"]
    S["📊 <b>Content sheet</b>"]

    E --> L1["<b>LLM: requested changes</b><br/>each quote verified against the email by code"]
    P --> V["<b>Vector reader</b><br/>panels · elements · fonts · hidden text"]
    S --> C["<b>Cell parser</b><br/>content sheet cells"]

    %% ---------- Analysis ----------
    subgraph ANALYSIS["Analysis"]
        direction LR
        R["<b>Rules engine</b><br/>FDA · GS1 · FALCPA as code"]
        L2["<b>LLM review</b><br/>knock-on changes the rules missed<br/><i>ids checked, never auto-approved</i>"]
    end

    V --> R
    C --> R
    V --> L2
    C --> L2

    %% ---------- Review ----------
    R --> Q["<b>Questions</b>"]
    L2 --> Q
    Q --> B["<b>Revision brief</b><br/>accept / edit / reject"]
    L1 --> B
    G["LLM designer guidance<br/>+ row Q&A"] -.-> B

    %% ---------- Output ----------
    B --> A["<b>Apply engine</b><br/>content-stream surgery +<br/>typesetting in the embedded fonts"]
    A --> D["<b>Draft v2 PDF</b>"]
    D --> VF["<b>Verify</b><br/>re-read v2 · pixel diff containment · barcode decode<br/>type size · contrast · rules"]

    VF --> OK["✅ <b>Ready</b>"]
    VF --> SO["⚠️ <b>Needs sign-off</b>"]
    VF --> BL["⛔ <b>Blocked</b>"]

    %% ---------- Styling ----------
    classDef input fill:#1f6feb,stroke:#58a6ff,color:#fff,stroke-width:1px
    classDef llm fill:#8957e5,stroke:#bc8cff,color:#fff,stroke-width:1px
    classDef code fill:#238636,stroke:#3fb950,color:#fff,stroke-width:1px
    classDef human fill:#9e6a03,stroke:#d29922,color:#fff,stroke-width:1px
    classDef out fill:#30363d,stroke:#8b949e,color:#fff,stroke-width:1px
    classDef ok fill:#238636,stroke:#3fb950,color:#fff
    classDef warn fill:#9e6a03,stroke:#d29922,color:#fff
    classDef bad fill:#da3633,stroke:#f85149,color:#fff

    class E,P,S input
    class L1,L2,G llm
    class V,C,R,A,VF code
    class Q,B human
    class D out
    class OK ok
    class SO warn
    class BL bad
```

**Legend:** 🔵 inputs · 🟣 LLM steps · 🟢 deterministic code · 🟠 human review · ⚪ artifact

### Engineering, not an LLM wrapper

| Technique | What it does |
|---|---|
| Vector-native extraction | Text, font, size, colour, drawing order and optional-content layer come straight from the PDF. No OCR errors. Dieline guide text is removed by layer. |
| Dieline panel detection | Cut and crease lines give the panel grid. Guide labels name the panels, including the principal display panel (PDP). |
| Occlusion analysis | Text drawn before an opaque shape that covers it is flagged as hidden. This catches the EU nutrition table under the US panel. |
| Barcode decoding from geometry | The UPC-A is read from the bar rectangles (95 modules, L/R codes). The check digit, module size and magnification are measured. |
| Type-size measurement | Each lowercase "o" is rendered at 1200 dpi and its ink height measured against 21 CFR 101.2(c). |
| Content-stream surgery | Standard PDF redaction rewrites the whole page; on the sample it thinned the GRANOLA headline's outline. BriefLine tracks the graphics and text matrices and deletes only the operators inside each change. Every other byte stays as it was. |
| Typesetting with embedded fonts | New copy is set in the pack's own subset fonts, after checking each glyph is present. A fit solver works around obstacles (text, images, logos, vector art) and the enclosing frame. Line breaks minimise raggedness, and paragraphs are re-justified. |
| Pixel-diff containment | v1 and v2 are rendered and compared, and the changed regions are grouped. Every changed pixel must fall inside an approved row; anything else blocks print. |
| Rules as code with citations | Net quantity, servings rounding, %DV, Atwater calories, allergens, claim consistency, the organic statement, GTIN rules. |
| Structured LLM use | Three narrow jobs: read the email, find knock-ons the rules missed, write designer guidance. All output comes through a fixed schema with full context. Quotes, element ids and cells are verified by code. AI rows start unapproved and can never fail a check on their own. |
| Evaluation harness | Answer keys for four emails measure recall and must-not violations. Every run applies and verifies the result. |

## Results (`python -m eval.run_eval`)

See [`eval/results.md`](eval/results.md). On mock fixtures: 28/28 expected rows and 12/12 expected questions are found across four emails, with 0 must-not violations and 0 unexpected pixel changes.

Non-food packs (`python -m eval.run_eval categories`, results in `eval/categories/results_*.md`): perfume, shoe box
and Rx carton. Mock, Gemini 3.5 Flash Lite and Groq gpt-oss-120b each find 19/19 rows and 6/6 questions, with 0
must-not violations, 4/4 planted errors caught, and every applied edit verified on the draft.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn briefline.server:app --port 8765
# open http://localhost:8765 and click "Analyse the change"
```

### AI providers

Every call goes through the Anthropic Python SDK. DeepSeek exposes an Anthropic-compatible endpoint, so one codebase runs on either provider.

| `BRIEFLINE_PROVIDER` | Key | Default model |
|---|---|---|
| `mock` (default) | none | Recorded responses in `fixtures/mock/`, with rule-based fallbacks for new emails |
| `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-flash` |
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` (set `BRIEFLINE_REASONING_MODEL=claude-opus-5-5` for the knock-on pass) |

- Live responses are cached on disk (`.cache/llm`), so repeat runs cost nothing.
- On a public deployment, set `BRIEFLINE_PASSCODE`. Visitors then get the recorded demo, and live AI runs only for `?passcode=...`.

### Tests

```bash
.venv/bin/python -m pytest -q tests
```

## Deploy (Docker, Render)

The `Dockerfile` builds Python 3.12 with Tesseract OCR. `render.yaml` deploys it as a Docker web service.

```bash
docker build -t briefline . && docker run -p 8000:8000 briefline
```

On Render: **New → Blueprint**, pick the repository, then set these secrets:

- `DEEPSEEK_API_KEY`, then change `BRIEFLINE_PROVIDER` to `deepseek` for live AI;
- optionally `BRIEFLINE_PASSCODE`.

Protections built in:

- per-address rate limit (`BRIEFLINE_RATE_PER_HOUR`);
- a daily cap on live-AI sessions (`BRIEFLINE_LIVE_SESSIONS_PER_DAY`), after which the app falls back to demo mode;
- upload size and type checks;
- uploaded files deleted after `BRIEFLINE_SESSION_TTL_HOURS`.

## Project layout

```
briefline/ingest      artwork + content-sheet readers
briefline/brief       email extraction, rules engine, AI review, guidance
briefline/checks      regulatory and consistency checks
briefline/apply       content-stream surgery and typesetting engine
briefline/verify      CV checks, diff containment, launch verdict
briefline/server.py   FastAPI backend
web/                  hand-built web app (no framework)
eval/                 test emails, answer keys, scorer
```

The regulatory notes are our own summaries for prototyping and are not legal advice.
