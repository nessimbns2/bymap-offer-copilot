# ByMap offer copilot (PFE 2027 selection test, IA-02)

A shop owner types a few words ("pizza thon 2 achetées 1 offerte ce weekend"). The copilot returns a
structured offer (JSON validated by a schema) and a post in French, Arabic and Derja. The shop owner
checks it, completes what is missing, and approves. **Nothing is published before that approval.**

The model is allowed to propose; it is never trusted to decide. Every value it extracts must come with
the exact words of the input that support it, and deterministic code drops anything it cannot find there.

## Screenshots

| 1. Proposal: superlative flagged, price "à compléter" | 2. Approved after the owner filled the price |
|---|---|
| ![proposal](docs/1-proposal-warnings.jpg) | ![approved](docs/2-approved.jpg) |

Approving before filling the price is refused by the server: *"À compléter avant de publier : price or discount"*.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # then paste a free Gemini key: https://aistudio.google.com/apikey
.venv\Scripts\uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

```powershell
.venv\Scripts\python -m pytest -q          # offline tests, fake model, no key needed
.venv\Scripts\python -m eval.run_eval      # real evaluation, 20 requests, writes eval/results.md
```

## Architecture

```
browser (app/static/index.html)
   │  POST /api/offers/generate {shop, text}
   ▼
FastAPI (app/main.py)
   ├─ llm.py        prompt from prompts/extract_v1.md → Gemini (JSON mode + response schema)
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
| `prompts/extract_v1.md` | The only prompt. Versioned by file name (`PROMPT_VERSION`). |
| `app/schema.py` | `Offer` schema (title, products, price, discount, start/end date, conditions) and the response schema sent to Gemini. |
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

## Choice of model

**Gemini 3.5 Flash-Lite** for the evaluation (Gemini 3.5 Flash also supported) through the REST API (no SDK, one HTTP call), with `thinkingLevel: low`:
- free tier, enough for development and this evaluation;
- native JSON mode with a response schema, so the output always parses;
- good French and Modern Standard Arabic; Derja is weaker (see limits);
- `thinkingLevel: low` halved the latency in my first trials (25 s → 12 s) and cut output tokens
  from ~2,300 to ~400 with the same extraction on the test request. Extraction does not need long reasoning.
- paid-tier price: $1.50 / 1M input tokens, $9.00 / 1M output tokens (thinking tokens included).

I also tried the newer `gemini-3.6-flash`, `3.7-flash` and `3.8-flash`: from my connection they timed
out or answered 503 (overloaded) repeatedly on the day I built this, so I could not evaluate them.
The model name and prices are in `.env`; switching model is one line, then re-run the evaluation.
Temperature 0.2: extraction must be stable; posts still vary a little.

## Evaluation

20 fictitious requests for 10 fictitious shops (café, pizzeria, clothes shop, bookshop, pastry shop,
hair salon, fast food, grocery, phone shop, gym), written in French, Arabic, Derja in Arabic letters
and Derja in Latin letters. 5 of them contain misleading wording. "Today" is fixed to Thursday
17 December 2026 so relative dates ("ce weekend", "ghodwa") have one right answer.

Model: `gemini-3.5-flash-lite / extract_v1` · 20 requests scored · reference date 2026-12-17

| Metric | Result |
|---|---|
| Field correct: price | 100 % (20/20) |
| Field correct: discount | 90 % (18/20) |
| Field correct: start_date | 100 % (20/20) |
| Field correct: end_date | 100 % (20/20) |
| Field correct: products | 100 % (20/20) |
| Requests with every field correct | 18/20 |
| Invented values, raw model output | 1 |
| Invented values, after guardrails | 1 |
| Misleading wording caught (rules only) | 5/5 |
| Misleading wording caught (rules + model flag) | 5/5 |
| False alarms on clean requests (rules / rules + model) | 0 / 1 of 15 |
| Posts showing a number not in the input (flagged) | 0/20 |
| Average / max response time | 14.39 s / 65.54 s |
| Average tokens in / out | 638 / 297 |
| Estimated cost per offer (paid tier) | $0.00093 |

**What went wrong (all 20 rows are in `eval/results.json`):**
- #7 "promo romans": the model returned `discount: "promo"`. The guardrail kept it because the word *is*
  in the input. It is not invented, but it is useless: a discount with no amount should be "to complete".
  This is the only invented-looking value and the next rule I would add.
- #15 "livraison gratuite": the model did not treat free delivery as a discount. Debatable, counted as an error.
- #17 "réparation écran pas chère": the model flagged it as misleading; my rules did not ("pas chère" is
  vague, not a superlative). One false alarm out of 15 clean requests, from the model flag only.
- Text quality is not measured by the table. Reading the outputs: in #2 the Arabic post says
  "هذا الأسبوع" (this week) instead of the weekend, and "بيتزا تونس" (Tunisia pizza) instead of tuna pizza
  (تونة). The Derja posts read naturally ("كيف تشري 2 بيتزا تون، تاخذ وحدة ببلاش") but were not reviewed
  by other native speakers.
- Latency varies a lot (5 s to 65 s): the free tier is shared and my connection dropped several times;
  the 65 s request includes retries.
- Each Gemini model has a free quota of 20 requests per day; I used up `gemini-3.5-flash`'s while building,
  so this table is `gemini-3.5-flash-lite`.

How to read it:
- *Invented values* = a price, date or discount returned when the input gives none. "Raw" is what the
  model wrote; "after guardrails" is what the shop owner sees.
- *Cost* = tokens × paid-tier price. On the free tier it is $0.
- A product is counted correct when the expected keyword appears in the extracted products.

### Cost for a shop (extension)

With the measured average of 638 input and 297 output tokens per offer on `gemini-3.5-flash-lite`
($0.30 / $2.50 per 1M tokens), one offer costs about **$0.0009**.
A shop publishing **20 offers a month** costs about **$0.019 per month** (≈ 0.06 TND),
or $0.056 if the owner regenerates each offer three times. For 1,000 shops: about $19 per month.
With `gemini-3.5-flash` ($1.50 / $9.00) the same offer would cost about 5× more.

Ways to cut it: keep the free tier for small shops; shorten the prompt (it is sent on every call);
generate the three posts only after the shop owner confirmed the fields; cache identical requests;
use Flash-Lite for extraction and Flash only for the Derja post.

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

- **Derja.** The model writes Derja that a Tunisian reader understands but it often drifts toward
  Modern Standard Arabic. It was not reviewed by several native speakers (the "Derja quality"
  extension was not done).
- **Grounding is literal.** A correct value paraphrased by the model with a wrong quote is removed
  (safe, but the shop owner has to retype it). A price written in words ("b dinar w nos") is accepted
  on the quote, without checking the amount.
- **Misleading-wording rules are a word list.** They catch the common cases in the dataset, not every
  phrasing. The model flags are the second net.
- **Date resolution** is done by the model; only the quote is checked, not the calendar arithmetic.
- 20 requests is a small set: the percentages move a lot with one error.
- Posts are not regenerated after the owner edits a field: if they add a price, they must also add it
  to the posts (a "regenerate posts from the approved fields" button is the next step).
- Warning messages are in English while the screen is in French.
- No authentication, one shop owner at a time, SQLite.

## Use of AI

I used Claude (Anthropic) as a coding assistant: it drafted parts of the FastAPI service, the HTML
screen, the tests and this README from my design (evidence-based grounding, rules after the model,
approval that keeps both versions). I wrote the evaluation cases and the expected values, checked them
by hand, chose the model and the thresholds, and ran the tests and the evaluation myself. The numbers
in the table come from `eval/run_eval.py`, not from an assistant. Gemini is the model inside the product.
