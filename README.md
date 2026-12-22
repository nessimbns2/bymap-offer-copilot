# ByMap offer copilot (PFE 2027 selection test, IA-02)

A shop owner types a few words ("pizza thon 2 achetées 1 offerte ce weekend"). The copilot returns a
structured offer (JSON validated by a schema) and a post in French, Arabic and Derja. The shop owner
checks it, completes what is missing, and approves. **Nothing is published before that approval.**

The model is allowed to propose; it is never trusted to decide. Every value it extracts must come with
the exact words of the input that support it, and deterministic code drops anything it cannot find there.

## What the brief asks, and where it is

| Brief (IA-02) | Where |
|---|---|
| 1. Text → offer JSON validated by a schema + posts in French, Arabic, Derja | `app/schema.py`, `schema/offer.schema.json`, `app/llm.py` |
| 2. Guardrails: never invent (→ "à compléter"), flag misleading wording | `app/guardrails.py`, [Guardrails](#guardrails) |
| 3. Human approval screen, nothing published before, record of generated vs approved | `app/static/index.html`, `app/main.py`, `app/store.py` |
| 4. Free-tier LLM, key out of the repo, prompts versioned in files | Gemini 3.5 Flash-Lite, `.env.example`, `prompts/extract_v1.md`, `prompts/extract_v2.md` |
| 5. Evaluation: 20 requests, 10 shops, fields, invented values, misleading caught, time, cost | `eval/dataset.jsonl`, `eval/run_eval.py`, [Evaluation](#evaluation) |
| 6. README: run, architecture, model choice, limits, Use of AI | this file |
| Extension: cost for 20 offers a month + how to reduce it | [Cost for a shop](#cost-for-a-shop-extension) |
| Extension (partial): Derja quality, measured v1 → v2 | [Prompt v1 vs v2](#prompt-v1-vs-v2-same-model-same-20-requests); no review by 2–3 other speakers yet |
| Tests | `tests/test_copilot.py` (offline, 25 tests) |

## Screenshots

| 1. Proposal: superlative flagged (rule + model opinion), price and discount "à compléter", weekend resolved to 26–27 Dec | 2. Approved after the owner filled the price and ticked the warnings; history keeps drafts and approved offers |
|---|---|
| ![proposal](docs/1-proposal-warnings.jpg) | ![approved](docs/2-approved.jpg) |

Approving before filling the price is refused by the server: *"À compléter avant de publier : prix ou remise"*.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # then paste a free Gemini key: https://aistudio.google.com/apikey
.venv\Scripts\uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

**Live demo:** https://bymap-offer-copilot.vercel.app (Vercel, FastAPI as one serverless function,
`api/index.py`). On Vercel the SQLite file lives in `/tmp`, so the history is temporary there, and the
demo runs on my free Gemini quota: if it says "Modèle indisponible", the daily quota is used up.

```powershell
.venv\Scripts\python -m pytest -q          # offline tests, fake model, no key needed
.venv\Scripts\python -m eval.run_eval      # real evaluation, 20 requests, writes eval/results.md
.venv\Scripts\python -m eval.run_eval --ids 2  # re-run only request #2 (after a network error) and merge
.venv\Scripts\python -c "import json; from app.schema import Offer; open('schema/offer.schema.json','w').write(json.dumps(Offer.model_json_schema(), indent=2) + '\n')"  # re-export the schema
```

## Architecture

```
browser (app/static/index.html)
   │  POST /api/offers/generate {shop, text}
   ▼
FastAPI (app/main.py)
   ├─ llm.py        prompt from prompts/extract_v2.md → Gemini (JSON mode + response schema)
   ├─ guardrails.py grounding check, numbers in posts, misleading wording   ← decides
   ├─ schema.py     Pydantic Offer / Proposal (the contract)
   └─ store.py      SQLite: generated version + approved version, side by side
   │
   │  POST /api/offers/{id}/approve {edited offer, edited texts, acknowledge_warnings}
   ▼
status draft → approved   (refused while a required field is empty or a warning is not acknowledged)
```

| File | Role |
|---|---|
| `prompts/extract_v2.md` | The prompt in use (v2: adds the Derja style guide). Versioned by file name (`PROMPT_VERSION`). |
| `prompts/extract_v1.md` | First version, kept to reproduce `eval/results_v1.md`. |
| `app/schema.py` | `Offer` schema (title, products, price, discount, start/end date, conditions) and the response schema sent to Gemini. |
| `schema/offer.schema.json` | The `Offer` JSON Schema, exported for other services (a test fails if it is out of date). |
| `app/guardrails.py` | All rules that do not depend on the model. |
| `app/llm.py` | Gemini REST call, retry on 429/503, token count and cost. |
| `app/store.py` | Audit record: input, generated proposal, approved version, timestamps. |
| `eval/dataset.jsonl` | 20 fictitious requests, 10 fictitious shops, expected values. |
| `eval/run_eval.py` | Runs the set on the real model and writes `eval/results.md` / `results.json`. |
| `tests/test_copilot.py` | Offline tests of the guardrails and the approval flow. |

### Guardrails

1. **Grounding (no invented values).** The model returns `{value, evidence}` for each price, discount,
   date, condition and product. `evidence` must be a quote of the shop owner's text (case, accents and
   spaces ignored). A price must also contain the same number (1500 millimes = 1.5 TND is accepted).
   If not, the value is removed, a warning says so, and the field is marked **to complete**.
   This works whatever the model does: even a model that invents is caught.
2. **Numbers in posts.** A post that shows a number not present in the input (or in the resolved dates)
   is flagged.
3. **Misleading wording.** Rules in French, Arabic, Derja (Arabic and Latin letters) and English:
   unverifiable superlatives ("les moins chers de Tunisie", "الأرخص", "a7sen"), "free" while a purchase
   or commitment is required, and a post that says "free" but hides the purchase condition.
   The model's own `flags` are shown too, as hints, never as the only check.
4. **Approval.** The server refuses approval if there is no price and no discount, no start date, or an
   empty post, and re-checks the *edited* texts: the shop owner must tick "I read the warnings" to
   publish something flagged. The generated version is never overwritten, so the record shows what the
   AI proposed and what the human approved.
5. **Derja style.** The Derja post is checked for formal-Arabic words ("سوف", "لدينا", "مجانا", "هذا" before
   a noun...). "العرض هذا" (after the noun) is everyday Tunisian and is not flagged.

## Choice of model

**Gemini 3.5 Flash-Lite** for the evaluation (Gemini 3.5 Flash also supported) through the REST API (no SDK, one HTTP call), with `thinkingLevel: low`:
- free tier, enough for development and this evaluation;
- native JSON mode with a response schema, so the output always parses;
- good French and Modern Standard Arabic; Derja needed a style guide in the prompt (see Evaluation);
- `thinkingLevel: low` halved the latency in my first trials (25 s → 12 s) and cut output tokens
  from ~2,300 to ~400 with the same extraction on the test request. Extraction does not need long reasoning.
- paid-tier price: Flash-Lite $0.30 / $2.50 per 1M input / output tokens; Flash $1.50 / $9.00 (thinking tokens included).

I also tried the newer `gemini-3.6-flash`, `3.7-flash` and `3.8-flash`: from my connection they timed
out or answered 503 (overloaded) repeatedly on the day I built this, so I could not evaluate them.
The model name and prices are in `.env`; switching model is one line, then re-run the evaluation.
Temperature 0.2: extraction must be stable; posts still vary a little.

## Evaluation

20 fictitious requests for 10 fictitious shops (café, pizzeria, clothes shop, bookshop, pastry shop,
hair salon, fast food, grocery, phone shop, gym), written in French, Arabic, Derja in Arabic letters
and Derja in Latin letters. 5 of them contain misleading wording. "Today" is fixed to Thursday
17 December 2026 so relative dates ("ce weekend", "ghodwa") have one right answer.

### Prompt v1 vs v2 (same model, same 20 requests)

v1 produced Derja that was often Modern Standard Arabic with a few dialect words ("استمتع بالعرض",
"هذا الويكاند"). v2 adds a Derja style guide to the prompt: words to use (زوز، برشا، توا، بلاش، كي تشري،
عنا، فما), formal words to avoid (سوف، لدينا، مجانا، الذي، استمتعوا) and three example posts for shops
that are **not** in the evaluation set, so the examples cannot leak the answers. To measure it, I added
a check (`guardrails.derja_style`) that counts formal-Arabic words in the Derja post; it is also shown
to the shop owner as a warning.

| | v1 (`results_v1.md`) | v2 (`results.md`) |
|---|---|---|
| Derja posts with formal-Arabic words | 4/20 | **0/20** |
| Requests with every field correct | 18/20 | 17/20 |
| Misleading wording caught | 5/5 | 5/5 |
| False alarms on 15 clean requests (rules / rules + model flag) | 0 / 1 | 0 / 2 |
| Average input tokens | 638 | 1,058 |
| Cost per offer (paid tier) | $0.00093 | $0.00105 |

Example, request #16 "coque offerte avec chaque téléphone acheté cette semaine", v2 Derja:
"هالجمعة في TechZone في سيدي بوزيد، كي تشري تلفون تاخو coque بلاش. إيجيو عنا 📱"

The trade-off is honest: v2 writes much better Derja for +66 % input tokens (+13 % cost), while
extraction is about the same (one more product miss on #16, see below). v2 is the default.
Request #2 first failed with a 503 from Gemini; it was re-run alone (`--ids 2`) and merged. The word-list metric is a proxy:
it proves the formal words are gone, not that the Derja is good; that still needs native speakers.

### Full v2 results

Model: `gemini-3.5-flash-lite / extract_v2` · 20 requests scored · reference date 2026-12-17

| Metric | Result |
|---|---|
| Field correct: price | 100 % (20/20) |
| Field correct: discount | 90 % (18/20) |
| Field correct: start_date | 100 % (20/20) |
| Field correct: end_date | 100 % (20/20) |
| Field correct: products | 95 % (19/20) |
| Requests with every field correct | 17/20 |
| Invented values, raw model output | 1 |
| Invented values, after guardrails | 1 |
| Misleading wording caught (rules only) | 5/5 |
| Misleading wording caught (rules + model flag) | 5/5 |
| False alarms on clean requests (rules / rules + model) | 0 / 2 of 15 |
| Posts showing a number not in the input (flagged) | 0/20 |
| Derja posts with formal-Arabic words (total words) | 0/20 (0) |
| Average / max response time | 11.62 s / 54.94 s |
| Average tokens in / out | 1058 / 291 |
| Estimated cost per offer (paid tier) | $0.00105 |

**What went wrong (all rows are in `eval/results.json`):**
- #7 "promo romans": the model returned `discount: "promo"`. The guardrail kept it because the word *is*
  in the input. It is not invented, but it is useless: a discount with no amount should be "to complete".
  This is the next rule I would add.
- #15 "livraison gratuite": the model did not treat free delivery as a discount. Debatable, counted as an
  error. In v2 the Derja post also misspelled the shop name ("إيبْسري باركة" for Épicerie Baraka).
- #16: the product "coque" was not extracted as a product (only mentioned in the post).
- Found while testing the screen by hand: the post "اشتر 2 واحصل على 1 مجاناً" was flagged as "free
  without the purchase condition" because the rule knew "اشتري" but not the imperative "اشتر" (nor
  "شراؤه"). Fixed by matching the Arabic roots (شتر، شرا) and kept as regression tests.
- False alarms come only from the model's own flags (e.g. "pas chère" in #17), never from the rules.
- In v1, the Arabic post of #2 said "هذا الأسبوع" (this week) instead of the weekend and "بيتزا تونس"
  (Tunisia pizza) instead of tuna pizza (تونة). The Arabic (MSA) post is not measured by any metric.
- Latency varies a lot (2 s to 55 s): the free tier is shared and my connection dropped several times;
  the slow requests include retries.
- Each Gemini model has a free quota of 20 requests per day; I used up `gemini-3.5-flash`'s while
  building, so these tables are `gemini-3.5-flash-lite`.

How to read it:
- *Invented values* = a price, date or discount returned when the input gives none. "Raw" is what the
  model wrote; "after guardrails" is what the shop owner sees.
- *Cost* = tokens × paid-tier price. On the free tier it is $0.
- A product is counted correct when the expected keyword appears in the extracted products.

### Cost for a shop (extension)

With the measured average of 1,058 input and 290 output tokens per offer (prompt v2) on
`gemini-3.5-flash-lite` ($0.30 / $2.50 per 1M tokens), one offer costs about **$0.001**.
A shop publishing **20 offers a month** costs about **$0.02 per month** (≈ 0.06 TND),
or $0.06 if the owner regenerates each offer three times. For 1,000 shops: about $21 per month.
With `gemini-3.5-flash` ($1.50 / $9.00) the same offer would cost about 5× more.

Ways to cut it: keep the free tier for small shops; shorten the prompt (it is sent on every call, and
the Derja guide made it 66 % longer: it could be cached with Gemini context caching); generate the
three posts only after the shop owner confirmed the fields; cache identical requests.

## Assumptions

- "Ce weekend" = the coming Saturday and Sunday; "cette semaine" = today to Sunday;
  "jusqu'à vendredi" gives an end date only, the start date stays **to complete**.
- Prices are in TND; a number followed by "millimes" is divided by 1000.
- "Free" is misleading only when a purchase or commitment is required and not clearly stated next to it.
  "2 achetées 1 offerte" states the purchase, so it is fine; "1 mois gratuit avec engagement 12 mois" is flagged.
- To publish, an offer needs a price *or* a discount, and a start date. End date is optional
  ("jusqu'à épuisement du stock").
- "Publish" here means the record's status becomes `approved`; there is no real ByMap API.

## Limits

- **Derja.** Prompt v2 removed the formal-Arabic words, but the posts were only checked by a word list
  and by me, not by 2–3 other native speakers (the full "Derja quality" extension was not done). The
  model can still pick odd words (in one manual test it wrote "بنزين", petrol, next to "بيتزا") or
  misspell a shop name: the shop owner's review is the real safety net.
- **Grounding is literal.** A correct value paraphrased by the model with a wrong quote is removed
  (safe, but the shop owner has to retype it). A price written in words ("b dinar w nos") is accepted
  on the quote, without checking the amount.
- **Misleading-wording rules are a word list.** They catch the common cases in the dataset, not every
  phrasing. The model flags are the second net.
- **Date resolution** is done by the model; only the quote is checked, not the calendar arithmetic.
- 20 requests is a small set: the percentages move a lot with one error.
- Posts are not regenerated after the owner edits a field: if they add a price, they must also add it
  to the posts (a "regenerate posts from the approved fields" button is the next step).
- No authentication, one shop owner at a time, SQLite.

## Use of AI

I built this with Claude (Anthropic) as a coding assistant, and I declare it fully:
- **Claude wrote most of the code**: the FastAPI service, the guardrails, the HTML screen, the tests,
  the evaluation script, the 20 evaluation cases with their expected values, and this README.
- **I chose or approved the design**, and can explain each choice: Gemini through the free API; never trusting the model's
  values without a quote from the input; refusing approval while fields are missing; keeping the
  generated and the approved version side by side; a Derja style guide (prompt v2) measured against v1.
- **I tested it by hand** in the browser. That is how the false "free without condition" warning on
  "اشتر 2 واحصل على 1 مجاناً" was found, and how I judged the Derja ("بنزين بيتزا" in v1).
- The numbers in the tables come from running `eval/run_eval.py` against Gemini, not from an assistant.
- Gemini 3.5 Flash-Lite is the model inside the product.

## Sources

- Gemini API pricing (paid tier, per 1M tokens): https://ai.google.dev/gemini-api/docs/pricing
- Gemini 3.5 Flash-Lite model page: https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite
- Gemini 3.6 Flash / 3.5 Flash-Lite release notes (3.5 Flash output price): https://ai.google.dev/gemini-api/docs/generate-content/whats-new-gemini-3.6
- Structured output (JSON mode + response schema): https://ai.google.dev/gemini-api/docs/structured-output
- Free-tier rate limits (20 requests/day/model seen on my key): https://aistudio.google.com/docs/rate-limits
- No external dataset was used: shops and requests are fictitious, written for this test.
