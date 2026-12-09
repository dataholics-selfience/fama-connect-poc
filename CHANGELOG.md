# Changelog

> **DEMONSTRATION ONLY** - not a production system; synthetic data; not legal advice.

This repository was built in one working session. "v0.1" is the first complete pass (never published);
"v0.2.0" is what is published. The entries below are what testing actually changed between the two - they are
the honest answer to "what did you change after the first version?".

## v0.2.0 - after red-team and mutation testing

**Found by writing adversarial cases against the narrative check (check 3), then fixed**
- Dates without digits ("arrives by Friday", "ships tomorrow") were not treated as dates -> `unverified_date`.
- Spelled-out money ("five hundred dollars") slipped past the `$` pattern -> `unverified_price`.
- Offer wording without a number ("free", "complimentary", "best price", "lowest price") -> `unverified_offer`.
- Spelled-out quantities ("within three weeks") already needed their own rule; "one week" is now caught while the
  idiom "one-time" stays allowed.

**Found by running the system end to end, then fixed**
- A quantity written before a color count ("1000 tote bags 3 colors, in 2 days") was not parsed.
- A vector-only search hit resolved "spaceship 500 units" to a pen. Product resolution now requires a lexical match;
  a vector-only match is a suggestion, never a resolution.
- A request with no quantity ("hello world") burned three model attempts and was *refused*. It is a problem with the
  request, not with the model, so it is now a denial by design (`quantity_missing`) answered at once, never retried.

**Found by mutation testing (12 deliberate bugs, each must turn the suite red)**
- 11 of 12 were caught immediately. The survivor: *"the advisory model may cancel a rule-based compliance review"*. No test
  had a rule firing while the model score was low. Two tests now pin who has the last word (rules decide, the model can
  only add review).

**UI**
- Admin dashboard values wrapped onto two lines ("12" shown as "1 / 2"); fixed.

## v0.1.0 - first complete pass (not published)

- Synthetic catalog, deterministic pricing and lead-time engine, hybrid search (BM25 + hashed n-gram vectors + RRF).
- Triple check (query, output, narrative), up to 3 attempts, named refusal, denial by design.
- SHA-256 hash-chained audit log, PII redaction, consent ledger, access/delete/opt-out requests.
- Advisory SHAP score on synthetic data, regulator pack, admin analytics, Prometheus-style metrics, structured logs.
