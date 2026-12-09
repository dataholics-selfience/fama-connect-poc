# Compliance map — US retail, privacy and AI governance

> **DEMONSTRATION ONLY — design mapping, not legal advice.** Laws change and apply differently by business, product and
> state. A real deployment needs qualified counsel to confirm applicability and wording. Nothing here certifies compliance.

## 1. Why there is no single "American GDPR"

The EU has one horizontal privacy regulation. The US has a **patchwork**: sector laws (children, health, finance,
marketing), FTC enforcement of unfair or deceptive practices, and a growing set of **state** comprehensive privacy laws
(California first, then Virginia, Colorado, Connecticut, Texas and others). A design that wants to travel therefore
implements the **common core** — notice, purpose limitation, minimization, access, deletion, opt-out of sale/sharing,
honouring opt-out signals, security, and substantiated claims — and keeps each state's specifics as configuration.

## 2. Control mapping

| Regime | What it asks of a quoting agent (summary) | Control in this repository | Test |
|---|---|---|---|
| **CCPA/CPRA** and comparable state privacy laws | Notice; know / access; delete; correct; opt out of sale/sharing; honour opt-out preference signals; limit use to disclosed purposes; reasonable security | PII redaction before any model call (`privacy.redact`); pseudonymous subjects (HMAC); consent ledger by purpose; `POST /v1/privacy/requests` access / delete / opt-out; **Global Privacy Control** (`Sec-GPC: 1`) recorded and honoured; retention purge; logs refuse personal-data fields | `test_privacy_audit.py`, `test_api_ops.py` |
| **FTC Act §5** (unfair or deceptive acts) | Claims must be truthful and substantiated | Check 3 never lets the narrative assert a claim the catalog does not hold as *verified*; absolutes ("guaranteed", "certified", "compliant") are never allowed; offers/discounts are never invented | `test_checks.py` (narrative red-team) |
| **FTC Made in USA Labeling Rule** | "Made in USA" requires "all or virtually all" US content | A "Made in USA" request on a product without that verified claim → review trigger `made_in_usa_unverified`; the phrase is blocked from the narrative | `test_engine.py` |
| **FTC Green Guides** | Environmental/"eco"/"non-toxic" claims need substantiation | `unsubstantiated_claim:*` review trigger; claim never asserted without a verified catalog entry | `test_engine.py`, `test_checks.py` |
| **CPSIA** (children's products) | Children's products need third-party testing and a Children's Product Certificate | Catalog flag **or** children's use in the request → always human review (`childrens_product`); the agent never states compliance | `test_engine.py` |
| **California Proposition 65** | Clear and reasonable warnings for listed chemicals | Flagged SKUs shipping to CA, or to an unknown state → `prop65_warning` review | `test_engine.py` |
| **FDA food-contact materials** | Materials in contact with food must be suitable | Drinkware/utensil SKUs → `food_contact_material` review | `test_engine.py` |
| **CAN-SPAM** | Commercial e-mail: no deceptive headers, opt-out honoured | Marketing e-mail is a *separate* consent purpose; the demo sends no e-mail | `test_privacy_audit.py` |
| **NIST AI RMF 1.0** (voluntary) | GOVERN, MAP, MEASURE, MANAGE | See §3 | — |

### Deliberately out of scope (would need work before real use)

* **COPPA** (data from children under 13) — the demo collects no data from children; a consumer-facing deployment must decide.
* **TCPA** (text messages), **state sales-tax** and **trade/customs** rules, **accessibility** (ADA/WCAG) of the pages.
* Verifying the **identity** of the person making an access/delete request (required in real CCPA/CPRA flows).
* Contractual terms: service-provider agreements with the model vendor, data-processing addenda, cross-border transfer.
* Anything that would require a lawyer to decide rather than an engineer to implement.

## 3. NIST AI RMF mapping

| Function | Intent | Concrete control here |
|---|---|---|
| **GOVERN** | Accountability, policy, transparency | Demo banner on every surface; model card; `docs/PRODUCT_DOCUMENT.md` states purpose, limits and owner; changes recorded in `CHANGELOG.md` |
| **MAP** | Context, intended use, risks | Intended-use and non-goals in the product document; risk register (§14 of the product document); the model card says what the advisory score is *not* |
| **MEASURE** | Test and track | 172 tests incl. adversarial and property tests; mutation spot-checks; metrics (`fama_check_failures_total`, attempts, latency); admin analytics |
| **MANAGE** | Respond, mitigate, monitor | Deterministic gates before release; 3-attempt retry then named refusal; human-review triggers; tamper-evident audit chain; regulator pack per decision |

## 4. Privacy data flow

```
customer text ──► redact PII ──► (model sees only the redacted text)
        │                                   │
        │ e-mail (optional)                  ▼
        └─► HMAC pseudonym ──► consent ledger ──► decision store (content, TTL = retention_days)
                                  │                       │
                                  └──────► audit chain: pseudonym + SHA-256 digests only (no content)
```

* **Minimization:** the raw message and raw e-mail are never stored; the redacted message is kept for `retention_days` (30).
* **Deletion:** content is erased, a tombstone (id, outcome, hashes) stays; the audit chain still verifies because it holds
  digests and pseudonyms, not content.
* **Suppression:** an opt-out of sale/sharing is retained after deletion (a suppression list must outlive the data it protects).
* **Pseudonym salt:** per process unless `FAMA_PII_SALT` is set; production needs managed key custody and rotation.
