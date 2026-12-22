"""Data shapes. `Offer` is the contract; its JSON Schema is exported to schema/offer.schema.json (kept in sync by a test)."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Shop(BaseModel):
    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    city: str = Field(min_length=1)


class GenerateRequest(BaseModel):
    shop: Shop
    text: str = Field(min_length=1, max_length=500)
    # Relative dates ("this weekend") are resolved against this day.
    reference_date: date = Field(default_factory=date.today)


class Offer(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    products: list[str] = Field(default_factory=list)
    price: float | None = Field(default=None, ge=0, description="Final price in TND")
    currency: Literal["TND"] = "TND"
    discount: str | None = Field(default=None, description="e.g. '-30%', 'buy 2 get 1 free'")
    start_date: date | None = None
    end_date: date | None = None
    conditions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def dates_in_order(self) -> "Offer":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date is after end_date")
        return self


class Texts(BaseModel):
    fr: str
    ar: str
    derja: str


class Warning(BaseModel):
    code: str
    message: str
    field: str | None = None


class Proposal(BaseModel):
    record_id: int | None = None
    offer: Offer
    texts: Texts
    to_complete: list[str] = Field(default_factory=list)
    warnings: list[Warning] = Field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class ApproveRequest(BaseModel):
    offer: Offer
    texts: Texts
    acknowledge_warnings: bool = False


# Shape the model must return. Every extracted value carries the words of the
# input it came from ("evidence"); guardrails drop values whose evidence is not there.
LLM_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "products": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"name": {"type": "STRING"}, "evidence": {"type": "STRING"}},
                "required": ["name", "evidence"],
            },
        },
        "price": {"$ref": "value_number"},
        "discount": {"$ref": "value_string"},
        "start_date": {"$ref": "value_string"},
        "end_date": {"$ref": "value_string"},
        "conditions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"value": {"type": "STRING"}, "evidence": {"type": "STRING"}},
                "required": ["value", "evidence"],
            },
        },
        "texts": {
            "type": "OBJECT",
            "properties": {"fr": {"type": "STRING"}, "ar": {"type": "STRING"}, "derja": {"type": "STRING"}},
            "required": ["fr", "ar", "derja"],
        },
        "flags": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["title", "products", "price", "discount", "start_date", "end_date", "conditions", "texts", "flags"],
}


def _value(kind: str) -> dict:
    return {
        "type": "OBJECT",
        "nullable": True,
        "properties": {
            "value": {"type": kind, "nullable": True},
            "evidence": {"type": "STRING", "nullable": True},
        },
        "required": ["value", "evidence"],
    }


# Gemini's responseSchema has no $ref: inline the two value shapes.
for _k, _v in list(LLM_RESPONSE_SCHEMA["properties"].items()):
    if _v.get("$ref") == "value_number":
        LLM_RESPONSE_SCHEMA["properties"][_k] = _value("NUMBER")
    elif _v.get("$ref") == "value_string":
        LLM_RESPONSE_SCHEMA["properties"][_k] = _value("STRING")
