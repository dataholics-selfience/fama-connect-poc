<div align="center">

# 🧾 Fama Connect PoC — a quote agent that is never *silently* wrong

**A language model drafts. Deterministic Python decides.**
Every answer passes a three-part check, or it is not given.

> ## ⚠️ DEMONSTRATION ONLY
> **Not a production system.** The catalog, customers and training data are **100 % synthetic**.
> The default language model is a **mock**. Regulatory mappings are a **design illustration, not legal advice** — validate with qualified counsel before any real use.

[![tests](https://img.shields.io/badge/tests-172%20passing-brightgreen)](#-tests-that-can-fail) [![mutation spot-checks](https://img.shields.io/badge/mutation%20spot--checks-12%2F12%20killed-brightgreen)](#-tests-that-can-fail) [![python](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml) [![data](https://img.shields.io/badge/data-synthetic%20only-orange)](#-what-is-and-is-not-real)

_Hodie non cras. (Amanhã não. Hoje!)_

</div>

---

## 0. The thesis

A quoting assistant for promotional products ("*500 thermos bottles, 2-color logo, delivery in 3 weeks*") is a good place to learn a hard lesson about LLMs: **the cost of a fluent wrong answer is a wrong price, a wrong date or a false compliance claim sent to a customer.**

So this demo splits the work the way an auditor would:

| The model may… | Only deterministic code may… |
|---|---|
| read free text and propose a structured request | decide whether that request is valid, read-only, in scope and grounded in the customer's own words |
| draft numbers | recompute every number and compare to the cent |
| write friendly prose | verify that every figure, date, claim and link in the prose exists in the verified facts |
| — | calculate prices, lead times and rush surcharges (the model never does) |
| — | decide whether a human compliance review is required |
| — | refuse, by name, when it cannot be sure |

> *In the last resort, refuse. But never be wrong.*

## 1. Pillars

| Pillar | What it means here | Where |
|---|---|---|
| 🎯 **Determinism** | Same request → same quote, byte for byte. The model is untrusted input, never an authority. | [`pricing.py`](src/fama_poc/pricing.py), [`checks.py`](src/fama_poc/checks.py) |
| 🔁 **Triple check, 3 attempts, named refusal** | Query → Output → Narrative. A failure is retried with the *named* failure as feedback, at most 3 times, then refused. | [`engine.py`](src/fama_poc/engine.py) |
| 🚫 **Denial by design ≠ failure** | Out-of-scope or infeasible requests (prompt injection, price override, MOQ, impossible date) are answered **at once and never retried**. | [`checks.scope_guard`](src/fama_poc/checks.py) |
| ⛓️ **Incorruptible audit chain** | SHA-256 hash chain; editing any block breaks every later hash, and `verify` names the first broken block. | [`audit.py`](src/fama_poc/audit.py) |
| 🔍 **Explainability (SHAP)** | An advisory "needs compliance review" score with per-quote SHAP values and an additivity proof. Rules decide; the score can only *add* review. | [`risk_model.py`](src/fama_poc/risk_model.py), [`scripts/setup_explainability.py`](scripts/setup_explainability.py) |
| 🔐 **Privacy by design** | PII redacted *before* any model call, pseudonymous subjects, consent ledger, purpose limitation, retention, access/delete/opt-out, Global Privacy Control. | [`privacy.py`](src/fama_poc/privacy.py) |
| 📜 **Regulator pack** | One verifiable record per decision: checks, attempts, numbers, SHAP, privacy actions, audit hashes. | [`regpack.py`](src/fama_poc/regpack.py) |
| 📈 **Observability + admin analytics** | JSON logs with trace IDs (PII-safe by construction), Prometheus metrics, an admin dashboard. | [`observability.py`](src/fama_poc/observability.py), [`analytics.py`](src/fama_poc/analytics.py) |

## 2. See it

| Ask for a quote — a check catches a wrong total, the retry delivers | Admin analytics | Regulator pack |
|---|---|---|
| ![quote](docs/screenshots/01-quote-retry.png) | ![admin](docs/screenshots/02-admin-analytics.png) | ![pack](docs/screenshots/03-regulator-pack.png) |

In the first screenshot the mock model drafted a total one cent too high (`4965.01`). Check 2 recomputed `4965.00`, failed the attempt by name (`number_mismatch`), and attempt 2 passed all three checks.

## 3. Architecture

```mermaid
flowchart TD
    A[Customer text] --> B[PII redaction<br/>email · phone · SSN · card · address]
    B --> C{Consent<br/>if contact details given}
    C -- missing --> D1[DENIED by design<br/>consent_required]
    C -- ok --> E{Scope guard<br/>injection · price override ·<br/>other customers · write actions ·<br/>certification · health claims}
    E -- hit --> D2[DENIED by design<br/>named code, no model call]
    E -- clear --> F

    subgraph F[Attempt 1..3 — feedback = named failures of the previous attempt]
      direction TB
      P[LLM: parse request] --> C1{CHECK 1 · QUERY<br/>schema · read-only · in scope ·<br/>grounded in the user's words}
      C1 -- pass --> R[Hybrid search + pricing engine<br/>authoritative numbers]
      R -- infeasible --> D3[DENIED by design<br/>below_moq · colors_exceed_max ·<br/>lead_time_infeasible]
      R --> DR[LLM: draft numbers] --> C2{CHECK 2 · OUTPUT<br/>recompute · compare to the cent}
      C2 -- pass --> RM[Compliance rules + SHAP score]
      RM --> NA[LLM: write prose] --> C3{CHECK 3 · NARRATIVE<br/>every number · date · claim ·<br/>link must exist in verified facts}
    end

    C1 -- fail --> RT[retry]
    C2 -- fail --> RT
    C3 -- fail --> RT
    RT -- attempts left --> P
    RT -- 3 failures --> X[REFUSED by name<br/>checks_exhausted]
    C3 -- pass --> OK[DELIVERED]

    OK --> L[(SHA-256 audit chain)]
    X --> L
    D1 --> L
    D2 --> L
    D3 --> L
    L --> RP[Regulator pack · analytics · metrics]
```

Three outcomes, never a fourth:

| Outcome | Meaning | Retried? |
|---|---|---|
| `delivered` | All three checks passed (on attempt 1, 2 or 3) | — |
| `denied` | The *request* is out of scope or infeasible — a correct, immediate answer | **never** |
| `refused` | The *model* failed the checks three times — a named refusal, no quote | already retried 3× |

HTTP `200` describes the transport; `outcome` describes the decision.

## 4. The three checks, precisely

**Check 1 — QUERY** *(is what the model proposed acceptable?)*
Schema and types · intent is `quote` · operations ⊆ `{read_catalog, price_quote}` (so a proposed `create_order` or `DROP TABLE` fails) · `sku`, if given, exists · **grounding**: quantity, color count, lead time and claim requests must appear in the customer's own words (as digits or number words) — a model that "hears" `5000` when the customer wrote `500` is caught.

**Check 2 — OUTPUT** *(are the numbers right?)*
The pricing engine recomputes unit price (price-break tier), extra-color run charge, setup fee, subtotal, rush surcharge, total and delivery date (business days, proof + production + transit). Every drafted field must equal the recomputation — **one cent off is a failure**, a malformed number is a failure, a date off by one day is a failure.

**Check 3 — NARRATIVE** *(does the prose say only verified things?)*
Every dollar amount, percentage, date (ISO, long-form, *and* "Friday"/"tomorrow"), bare number, **spelled-out number** ("three weeks", "twenty-one days", "five hundred dollars"), claim phrase ("Made in USA", "BPA-free", …) and link must exist in the verified fact set. Absolutes ("guaranteed", "certified", "compliant") and offers ("discount", "free", "best price") are never allowed — the quote agent has no authority to make them.

The mock model can inject 14 named faults (`wrong_total`, `invented_discount`, `fabricated_claim`, `spelled_number`, `unknown_sku`, `write_operation`, …) so every retry path is demonstrable and tested.

## 5. Quickstart

```bash
git clone <this repo> && cd fama-connect-poc
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

python scripts/setup_explainability.py      # synthetic data → train → SHAP additivity proof → model card
python -m pytest                            # 172 tests, no API keys, no network

uvicorn fama_poc.app:get_app --factory --port 8000
python scripts/seed_demo.py                 # in a second terminal: fills the dashboard with a realistic mix
```

Open **http://127.0.0.1:8000** (try it), **/admin?token=demo-admin** (analytics), **/docs** (OpenAPI), **/metrics**.
The admin token is a documented demo value; set `FAMA_ADMIN_TOKEN` to change it.

```bash
curl -s localhost:8000/v1/quotes -H 'content-type: application/json' \
  -d '{"message":"500 thermos bottles, 2-color logo, delivery in 3 weeks"}' | python -m json.tool

# prove a retry: the mock drafts a total one cent off, check 2 catches it, attempt 2 passes
curl -s localhost:8000/v1/quotes -H 'content-type: application/json' \
  -d '{"message":"500 thermos bottles, 2-color logo, delivery in 3 weeks","simulate_faults":["wrong_total"]}'

curl -s localhost:8000/v1/audit/verify
```

### Endpoints

| Method & path | Purpose |
|---|---|
| `POST /v1/quotes` | Ask for a quote → `delivered` / `denied` / `refused` with the full check trail |
| `GET /v1/quotes/{id}` | Re-read a decision |
| `GET /v1/audit/verify` · `GET /v1/audit/blocks` | Verify the hash chain · list blocks (filter by `trace_id`) |
| `GET /v1/regulator-pack/{id}?format=json\|html` 🔒 | The per-decision regulator pack |
| `POST /v1/privacy/consent` · `POST /v1/privacy/requests` | Consent ledger · access / delete / opt-out-of-sale-or-sharing |
| `GET /v1/admin/analytics` · `GET /admin` 🔒 | Analytics (JSON and dashboard) |
| `POST /v1/admin/retention/purge` 🔒 | Erase content past its retention period |
| `GET /v1/explainability/model-card` | Model card of the advisory score |
| `GET /v1/catalog` · `GET /v1/search?q=` | Synthetic catalog · hybrid search |
| `GET /metrics` · `GET /healthz` | Prometheus text · health |

🔒 = `X-Admin-Token` header (or `?token=` for the browser demo).

### Plugging in a real model

```bash
export FAMA_LLM=openai          # or: anthropic
export OPENAI_API_KEY=...       # keys come from the environment only
export FAMA_LLM_MODEL=<model id of your choice>   # no default: model ids go stale
```

The adapters ([`llm.py`](src/fama_poc/llm.py)) are tested against a mocked HTTP transport (request shape, JSON extraction, retry feedback, garbage output → failed attempt, not a crash). **They have not been run against a live API in this repository.** The guarantees do not depend on which model is plugged in — that is the point.

## 6. Compliance by design (US retail) — a mapping, not legal advice

There is **no single federal "American GDPR"**. Obligations come from a patchwork; this demo maps controls to the ones a promotional-products business meets most often:

| Area | Regime (design mapping) | Control in this repo |
|---|---|---|
| Consumer privacy | **CCPA/CPRA** and comparable state laws | PII redaction before the model · consent ledger · access / delete / opt-out requests · **Global Privacy Control** (`Sec-GPC: 1`) honoured · retention purge |
| Marketing claims | **FTC Act §5**, Made in USA Labeling Rule, Green Guides | A claim is **never asserted** unless the catalog holds it as verified; requested-but-unverified claims trigger human review |
| Children's products | **CPSIA** | Children's products and children's use always route to human review |
| Chemical warnings | **California Prop 65** | Flagged SKUs shipping to CA (or unknown state) route to review |
| Food contact | **FDA food-contact materials** | Drinkware/utensils route to review |
| Marketing e-mail | **CAN-SPAM** | Separate consent purpose; the demo sends nothing |
| AI governance | **NIST AI RMF** (voluntary) | GOVERN/MAP/MEASURE/MANAGE mapped to controls and tests |

Full table, with what is deliberately *out of scope*: [`docs/COMPLIANCE_MAP.md`](docs/COMPLIANCE_MAP.md).

## 7. Explainability, honestly

`python scripts/setup_explainability.py` generates **synthetic** orders, trains a small gradient-boosting model for "needs compliance review", proves SHAP additivity (`base + Σ SHAP = model output`, max error ≈ 1e-15 on 200 hold-out rows), and writes a model card and an SVG summary ([`docs/explainability/`](docs/explainability/)).

**Read this before being impressed:** the labels come from a hand-written rule plus noise, so the model re-learns that rule. It demonstrates the *plumbing* — training, per-decision SHAP, additivity, model card, regulator-pack integration — not real-world predictive power. The deterministic rules in [`compliance.py`](src/fama_poc/compliance.py) stay the authority, and a test proves a low score can never cancel a rule that fired.

## 8. 🧪 Tests that can fail

```bash
python -m pytest        # 172 tests
```

* **Real path:** requests go through the FastAPI app (HTTP), not just unit calls.
* **One adversarial input per "never / always / exactly"** in the spec — see [`tests/test_checks.py`](tests/test_checks.py) (62 red-team cases for the checks alone).
* **Every injected fault** must be caught by *the check that owns it* and recovered on attempt 2; three failures must end in a refusal; denials must never touch the model (the test asserts zero model calls).
* **Property test:** whatever faults are injected, a delivered answer re-passes all three checks against the engine's own truth.
* **Mutation spot-checks:** 12 deliberate bugs (tolerate one cent, ignore prices, allow write operations, skip grounding, audit ignores payload, drop PII redaction, delete keeps content, model can cancel review, …). Each makes the suite fail. The first run caught 11 of 12; the survivor exposed a missing test, now added (see [CHANGELOG](CHANGELOG.md)).
* **Tamper test:** edit one audit block (in memory, and in the persisted file) → `verify` names exactly that block.
* **Hygiene test:** no secret-shaped strings, no unexpected e-mail addresses, demo banner present.

## 9. What is and is not real

| Real | Synthetic / simulated |
|---|---|
| The checks, the pricing engine, the hash chain, the redaction, the consent ledger, the DSR flows, the metrics, the tests | The catalog (invented, seeded, reproducible — [`scripts/generate_catalog.py`](scripts/generate_catalog.py)) |
| SHAP values and their additivity proof | The training data and its labels |
| Adapter request/response handling (against a mock transport) | The language model by default (`MockLLM`); no live API call has been made from this repo |

## 10. Limitations (read these)

* Demonstration only; no production hardening: single process, in-memory stores (the audit chain can persist to a file), no authentication beyond a demo admin token, no rate limiting.
* **The hash chain proves tamper-evidence, not authorship.** Production needs external anchoring (e.g. periodic head-hash publication) and key custody.
* **Identity verification** for access/delete requests is not implemented (real CCPA/CPRA flows require it).
* The grounding check is deliberately strict and English-only; legitimate paraphrases may be refused. Refusing is the intended failure mode.
* Holidays are not modelled in lead times; transit is a flat 3 business days.
* The "semantic" half of search is hashed character n-grams, a stand-in for real embeddings.
* A real model may need prompt tuning to pass check 3 on the first attempt; the retry loop passes it the *named* failures to help.

## 11. Authorship and AI-assisted development

* **Author and owner:** Daniel Nobrega Mendes — the architecture, the decision to separate "model drafts / code decides", the three-check design, the retry-then-refuse policy, the audit-chain and regulator-pack concepts, and the compliance scoping.
* **AI assistance:** the implementation in this repository was drafted with **Claude Code** (Anthropic) under the author's direction, then run, tested and reviewed. I am telling you because you should know, and because the interesting question is whether the *design* holds up — the tests are there so you do not have to take my word for it.
* **Clean-room:** written from scratch for this demonstration. It contains no code, data, prompts, schemas or identifiers from any employer's or client's systems; the concepts are general ones I have described publicly. All data is synthetic.
* Layout: `src/fama_poc/` (library) · `tests/` · `scripts/` · `data/` (synthetic catalog) · `docs/` (product document, compliance map, model card, screenshots).

## 12. More

* 📄 [`docs/PRODUCT_DOCUMENT.md`](docs/PRODUCT_DOCUMENT.md) — the full product document (PDF: [`docs/PRODUCT_DOCUMENT.pdf`](docs/PRODUCT_DOCUMENT.pdf))
* 🗺️ [`docs/COMPLIANCE_MAP.md`](docs/COMPLIANCE_MAP.md) — US regulation mapping and NIST AI RMF
* 📝 [`CHANGELOG.md`](CHANGELOG.md) — what testing changed between v0.1 and v0.2

---

<div align="center">

**Built by Daniel Nobrega Mendes** — Senior AI Engineer / Solutions Architect
💼 [linkedin.com/in/danielnmendes](https://www.linkedin.com/in/danielnmendes/) · 📧 innovagenoi@gmail.com

_MIT licensed · DEMONSTRATION ONLY · synthetic data · not legal advice_

</div>
