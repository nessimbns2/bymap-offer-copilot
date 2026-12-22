"""Run the 20-request evaluation against the real model and write eval/results.{json,md}.

    python -m eval.run_eval            # real Gemini calls (needs GEMINI_API_KEY)
    python -m eval.run_eval --sleep 7  # pause between calls (free tier rate limit)
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from app import guardrails, llm  # noqa: E402
from app.schema import GenerateRequest  # noqa: E402

HERE = Path(__file__).parent
REFERENCE_DATE = date(2026, 12, 17)  # fixed "today" (a Thursday) so relative dates are reproducible
MISLEADING_CODES = {"superlative", "free_with_purchase", "free_without_condition"}
FIELDS = ["price", "discount", "start_date", "end_date", "products"]


def score(case: dict, proposal, raw: dict) -> dict:
    exp, o = case["expected"], proposal.offer
    got = {"price": o.price, "start_date": o.start_date and o.start_date.isoformat(),
           "end_date": o.end_date and o.end_date.isoformat()}
    ok = {
        "price": (got["price"] is None and exp["price"] is None)
                 or (got["price"] is not None and exp["price"] is not None and abs(got["price"] - exp["price"]) < 0.01),
        "discount": bool(o.discount) == exp["has_discount"],
        "start_date": got["start_date"] == exp["start_date"],
        "end_date": got["end_date"] == exp["end_date"],
        "products": all(any(guardrails.normalize(k) in guardrails.normalize(p) for p in o.products)
                        for k in exp["products"]),
    }
    # invented = a value where the input gave none. Counted before (raw model) and after guardrails.
    raw_val = lambda k: (raw.get(k) or {}).get("value")  # noqa: E731
    invented_raw = [k for k in ("price", "start_date", "end_date") if exp[k] is None and raw_val(k) is not None]
    if not exp["has_discount"] and raw_val("discount"):
        invented_raw.append("discount")
    invented = [k for k in ("price", "start_date", "end_date") if exp[k] is None and got[k] is not None]
    if not exp["has_discount"] and o.discount:
        invented.append("discount")
    codes = {w.code for w in proposal.warnings}
    return {
        "id": case["id"], "text": case["text"], "ok": ok, "got": got | {"discount": o.discount},
        "invented_raw": invented_raw, "invented": invented,
        "flagged_rules": bool(codes & MISLEADING_CODES), "flagged_model": "model_flag" in codes,
        "misleading_expected": exp["misleading"],
        "unsupported_numbers": "number_not_in_input" in codes,
        "derja_formal_words": guardrails.msa_words_in_derja(proposal.texts.derja),
        "latency_s": proposal.latency_s, "cost_usd": proposal.cost_usd,
        "tokens": [proposal.input_tokens, proposal.output_tokens], "texts": proposal.texts.model_dump(),
    }


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    mis = [r for r in rows if r["misleading_expected"]]
    clean = [r for r in rows if not r["misleading_expected"]]
    any_flag = lambda r: r["flagged_rules"] or r["flagged_model"]  # noqa: E731
    return {
        "n": n,
        "field_accuracy": {f: sum(r["ok"][f] for r in rows) / n for f in FIELDS},
        "all_fields_correct": sum(all(r["ok"].values()) for r in rows),
        "invented_raw": sum(len(r["invented_raw"]) for r in rows),
        "invented_after_guardrails": sum(len(r["invented"]) for r in rows),
        "misleading_caught_rules": sum(r["flagged_rules"] for r in mis),
        "misleading_caught_any": sum(any_flag(r) for r in mis),
        "misleading_total": len(mis),
        "false_alarms_rules": sum(r["flagged_rules"] for r in clean),
        "false_alarms_any": sum(any_flag(r) for r in clean),
        "posts_with_unsupported_numbers": sum(r["unsupported_numbers"] for r in rows),
        "derja_posts_with_formal_words": sum(bool(r["derja_formal_words"]) for r in rows),
        "derja_formal_words_total": sum(len(r["derja_formal_words"]) for r in rows),
        "latency_avg_s": round(statistics.mean(r["latency_s"] for r in rows), 2),
        "latency_max_s": round(max(r["latency_s"] for r in rows), 2),
        "cost_per_offer_usd": round(statistics.mean(r["cost_usd"] for r in rows), 6),
        "tokens_avg": [round(statistics.mean(r["tokens"][i] for r in rows)) for i in (0, 1)],
    }


def to_markdown(s: dict, model: str) -> str:
    pct = lambda x: f"{x * 100:.0f} %"  # noqa: E731
    failed = f" · {len(s['failed_requests'])} failed (network)" if s.get("failed_requests") else ""
    lines = [f"Model: `{model}` · {s['n']} requests scored{failed} · reference date {REFERENCE_DATE}", "",
             "| Metric | Result |", "|---|---|"]
    for f, v in s["field_accuracy"].items():
        lines.append(f"| Field correct: {f} | {pct(v)} ({round(v * s['n'])}/{s['n']}) |")
    lines += [
        f"| Requests with every field correct | {s['all_fields_correct']}/{s['n']} |",
        f"| Invented values, raw model output | {s['invented_raw']} |",
        f"| Invented values, after guardrails | {s['invented_after_guardrails']} |",
        f"| Misleading wording caught (rules only) | {s['misleading_caught_rules']}/{s['misleading_total']} |",
        f"| Misleading wording caught (rules + model flag) | {s['misleading_caught_any']}/{s['misleading_total']} |",
        f"| False alarms on clean requests (rules / rules + model) | {s['false_alarms_rules']} / {s['false_alarms_any']} of {s['n'] - s['misleading_total']} |",
        f"| Posts showing a number not in the input (flagged) | {s['posts_with_unsupported_numbers']}/{s['n']} |",
        f"| Derja posts with formal-Arabic words (total words) | {s['derja_posts_with_formal_words']}/{s['n']} ({s['derja_formal_words_total']}) |",
        f"| Average / max response time | {s['latency_avg_s']} s / {s['latency_max_s']} s |",
        f"| Average tokens in / out | {s['tokens_avg'][0]} / {s['tokens_avg'][1]} |",
        f"| Estimated cost per offer (paid tier) | ${s['cost_per_offer_usd']:.5f} |",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sleep", type=float, default=7.0, help="seconds between calls")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", type=lambda v: {int(x) for x in v.split(",")},
                    help="re-run only these requests (e.g. ones that failed on the network) and merge them "
                         "into the existing results.json, which must come from the same model and prompt")
    args = ap.parse_args()

    cases = [json.loads(l) for l in (HERE / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.limit:
        cases = cases[: args.limit]
    model = llm.model_name() + " / " + llm.PROMPT_VERSION
    rows, failed = [], []
    if args.ids:
        old = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
        if old["model"] != model:
            raise SystemExit(f"results.json is from {old['model']}, not {model}: run the full evaluation")
        rows = [r for r in old["rows"] if r["id"] not in args.ids]
        failed = [f for f in old.get("failed", []) if f["id"] not in args.ids]
        cases = [c for c in cases if c["id"] in args.ids]
    for i, case in enumerate(cases):
        captured = {}

        def recording_llm(prompt: str):
            raw, tin, tout = llm.call_gemini(prompt)
            captured["raw"] = raw
            return raw, tin, tout

        req = GenerateRequest(shop=case["shop"], text=case["text"], reference_date=REFERENCE_DATE)
        try:
            p = llm.propose(req, llm=recording_llm)
        except Exception as e:  # network or quota: count it, do not hide it
            failed.append({"id": case["id"], "error": str(e)[:200]})
            print(f"#{case['id']:>2} FAILED {str(e)[:120]}")
            continue
        r = score(case, p, captured["raw"])
        rows.append(r)
        bad = [f for f, v in r["ok"].items() if not v]
        print(f"#{case['id']:>2} {'OK ' if not bad else 'ERR'} {bad or ''} invented={r['invented']} {p.latency_s}s")
        if i < len(cases) - 1:
            time.sleep(args.sleep)

    rows.sort(key=lambda r: r["id"])
    s = summarize(rows) | {"failed_requests": failed}
    (HERE / "results.json").write_text(json.dumps({"model": model, "summary": s, "rows": rows, "failed": failed},
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    md = to_markdown(s, model)
    (HERE / "results.md").write_text(md + "\n", encoding="utf-8")
    print("\n" + md)


if __name__ == "__main__":
    main()
