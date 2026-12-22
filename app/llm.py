"""Gemini call (REST, no SDK) + assembly of a Proposal. The LLM proposes; guardrails.py decides."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

from . import guardrails
from .schema import LLM_RESPONSE_SCHEMA, GenerateRequest, Offer, Proposal, Texts, Warning

PROMPT_VERSION = os.getenv("PROMPT_VERSION", "extract_v2")
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def price_per_million() -> tuple[float, float]:
    # USD per 1M input / output tokens, from Google's paid-tier price list (see README). Free tier costs 0.
    return float(os.getenv("PRICE_IN_PER_M", "0.30")), float(os.getenv("PRICE_OUT_PER_M", "2.50"))


def build_prompt(req: GenerateRequest) -> str:
    template = (PROMPTS_DIR / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    return template.format(
        shop_name=req.shop.name, shop_category=req.shop.category, shop_city=req.shop.city,
        reference_date=req.reference_date.isoformat(),
        reference_weekday=req.reference_date.strftime("%A"), text=req.text,
    )


def call_gemini(prompt: str) -> tuple[dict, int, int]:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set (copy .env.example to .env)")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "responseSchema": LLM_RESPONSE_SCHEMA,
            # extraction does not need long reasoning: low thinking cuts latency and output tokens
            "thinkingConfig": {"thinkingLevel": os.getenv("THINKING_LEVEL", "low")},
        },
    }
    last = None
    for attempt in range(4):  # free tier answers 429/503 under load, networks drop: back off and retry
        try:
            r = httpx.post(API.format(model=model_name()), json=body, timeout=90,
                           headers={"x-goog-api-key": key})
        except httpx.TransportError as e:
            if attempt == 3:
                raise
            last = e
            time.sleep(2 ** attempt * 3)
            continue
        if r.status_code in (429, 500, 503):
            last = r
            time.sleep(2 ** attempt * 3)
            continue
        r.raise_for_status()
        data = r.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        out_tokens = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
        return json.loads(text), usage.get("promptTokenCount", 0), out_tokens
    last.raise_for_status()  # 4 overloaded answers in a row: surface the last HTTP error


def propose(req: GenerateRequest, llm=None) -> Proposal:
    """llm is injectable so tests run without network; resolved at call time so monkeypatching works."""
    llm = llm or call_gemini
    t0 = time.perf_counter()
    raw, tin, tout = llm(build_prompt(req))
    latency = time.perf_counter() - t0

    fields, to_complete, warnings = guardrails.apply_grounding(raw, req.text)
    offer = Offer(**fields)
    t = raw.get("texts") or {}
    texts = Texts(fr=t.get("fr", ""), ar=t.get("ar", ""), derja=t.get("derja", ""))

    warnings += guardrails.unsupported_numbers(texts, offer, req.text)
    warnings += guardrails.misleading(req.text, texts, offer)
    warnings += guardrails.derja_style(texts)
    # the model's own flags are kept as hints, never as the only check
    warnings += [Warning(code="model_flag", message=f"Avis du modèle : {f}") for f in raw.get("flags") or []]

    p_in, p_out = price_per_million()
    return Proposal(
        offer=offer, texts=texts, to_complete=to_complete, warnings=warnings,
        model=f"{model_name()} / {PROMPT_VERSION}", latency_s=round(latency, 2),
        input_tokens=tin, output_tokens=tout,
        cost_usd=round((tin * p_in + tout * p_out) / 1e6, 6),
    )
