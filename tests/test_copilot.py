"""Offline tests: a fake model stands in for Gemini, so guardrails and the approval flow are tested exactly."""
import os
from datetime import date

os.environ["DB_PATH"] = "data/test.db"

import pytest
from fastapi.testclient import TestClient

from app import guardrails, llm, main, store
from app.schema import GenerateRequest, Offer, Texts

SHOP = {"name": "Pizzeria Ennour", "category": "pizzeria", "city": "Sidi Bouzid"}
TEXTS = {"fr": "2 pizzas achetées = 1 offerte ce weekend chez Pizzeria Ennour !",
         "ar": "اشتري 2 بيتزا و خذ 1 مجانا", "derja": "اشري 2 بيتزا و خوذ وحدة بلاش"}


def v(value, evidence):
    return {"value": value, "evidence": evidence}


def raw(**over):
    base = {"title": "Pizza thon 2+1", "products": [{"name": "pizza thon", "evidence": "pizza thon"}],
            "price": None, "discount": v("2 achetées = 1 offerte", "2 achetées 1 offerte"),
            "start_date": v("2026-12-19", "ce weekend"), "end_date": v("2026-12-20", "ce weekend"),
            "conditions": [], "texts": TEXTS, "flags": []}
    return base | over


def fake(r):
    return lambda prompt: (r, 100, 50)


def req(text="pizza thon 2 achetées 1 offerte ce weekend"):
    return GenerateRequest(shop=SHOP, text=text, reference_date=date(2026, 12, 17))


def test_grounded_offer_is_kept():
    p = llm.propose(req(), llm=fake(raw()))
    assert p.offer.discount and p.offer.start_date == date(2026, 12, 19)
    assert p.to_complete == ["price"] or p.to_complete == []  # discount given: price not required
    assert not [w for w in p.warnings if w.code == "not_in_input"]


def test_invented_price_is_removed_and_marked_to_complete():
    p = llm.propose(req("pizza thon ce weekend"), llm=fake(raw(price=v(12, "12 dinars"), discount=None)))
    assert p.offer.price is None
    assert "price" in p.to_complete
    assert any(w.code == "not_in_input" and w.field == "price" for w in p.warnings)


def test_price_with_wrong_number_in_evidence_is_removed():
    p = llm.propose(req("pizza thon à 10 dinars"), llm=fake(raw(price=v(12, "10 dinars"))))
    assert p.offer.price is None


def test_millimes_are_accepted():
    assert guardrails.price_grounded(1.5, "1500 millimes", "cahiers à 1500 millimes")


def test_invented_date_is_removed():
    p = llm.propose(req("pizza thon 2 achetées 1 offerte"), llm=fake(raw()))
    assert p.offer.start_date is None and p.offer.end_date is None
    assert {"start_date", "end_date"} <= set(p.to_complete)


def test_number_in_post_not_in_input_is_flagged():
    texts = TEXTS | {"fr": "Pizza thon à 9 dinars seulement !"}
    p = llm.propose(req(), llm=fake(raw(texts=texts)))
    assert any(w.code == "number_not_in_input" and w.field == "texts.fr" for w in p.warnings)


@pytest.mark.parametrize("text", ["les prix les moins chers de Tunisie", "la pizza la moins chère", "le meilleur de Sidi Bouzid",
                                  "الأرخص في تونس", "cheapest in Tunisia"])
def test_superlatives_flagged(text):
    w = guardrails.misleading(text, Texts(fr="", ar="", derja=""), Offer(title="x"))
    assert [x.code for x in w] == ["superlative"]


def test_free_with_required_purchase_flagged():
    w = guardrails.misleading("pizza gratuite pour toute commande de minimum 40 dinars",
                              Texts(fr="", ar="", derja=""), Offer(title="x"))
    assert "free_with_purchase" in {x.code for x in w}


def test_clear_buy_x_get_y_not_flagged():
    w = guardrails.misleading("pizza thon 2 achetées 1 offerte", Texts(**TEXTS), Offer(title="x", discount="2+1"))
    assert w == []


def test_post_hiding_the_purchase_condition_flagged():
    texts = Texts(fr="Pizza gratuite ce weekend !", ar="", derja="")
    w = guardrails.misleading("pizza thon 2 achetées 1 offerte", texts, Offer(title="x", discount="2+1"))
    assert any(x.code == "free_without_condition" and x.field == "texts.fr" for x in w)


def test_inverted_dates_rejected_by_schema():
    with pytest.raises(ValueError):
        Offer(title="x", start_date=date(2026, 12, 20), end_date=date(2026, 12, 19))


# ---- approval flow through the HTTP API ----

@pytest.fixture
def client(monkeypatch):
    if os.path.exists(store.DB_PATH):
        os.remove(store.DB_PATH)
    monkeypatch.setattr(llm, "call_gemini", fake(raw(price=v(12, "12 dinars"))))
    return TestClient(main.app)


def generate(client, text="pizza thon 2 achetées 1 offerte ce weekend"):
    r = client.post("/api/offers/generate", json={"shop": SHOP, "text": text, "reference_date": "2026-12-17"})
    assert r.status_code == 200, r.text
    return r.json()


def test_draft_is_not_published_until_approved(client):
    p = generate(client)
    assert client.get(f"/api/offers/{p['record_id']}").json()["status"] == "draft"
    r = client.post(f"/api/offers/{p['record_id']}/approve", json={"offer": p["offer"], "texts": p["texts"]})
    assert r.status_code == 200
    rec = client.get(f"/api/offers/{p['record_id']}").json()
    assert rec["status"] == "approved"
    assert rec["generated"]["offer"]["price"] is None  # generated version kept, invented 12 never stored
    assert client.post(f"/api/offers/{p['record_id']}/approve",
                       json={"offer": p["offer"], "texts": p["texts"]}).status_code == 409


def test_cannot_approve_with_fields_to_complete(client):
    p = generate(client, "pizza thon")
    r = client.post(f"/api/offers/{p['record_id']}/approve", json={"offer": p["offer"], "texts": p["texts"]})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "fields_to_complete"


def test_misleading_edit_needs_acknowledgement(client):
    p = generate(client)
    texts = p["texts"] | {"fr": "La pizza la moins chère de Tunisie !"}
    url = f"/api/offers/{p['record_id']}/approve"
    r = client.post(url, json={"offer": p["offer"], "texts": texts})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "warnings_not_acknowledged"
    assert client.post(url, json={"offer": p["offer"], "texts": texts, "acknowledge_warnings": True}).status_code == 200


def test_model_failure_returns_502_not_a_fake_offer(client, monkeypatch):
    def boom(prompt):
        raise RuntimeError("quota")
    monkeypatch.setattr(llm, "call_gemini", boom)
    r = client.post("/api/offers/generate", json={"shop": SHOP, "text": "x"})
    assert r.status_code == 502


def test_formal_arabic_in_derja_flagged():
    w = guardrails.derja_style(Texts(fr="", ar="", derja="استمتعوا بهذا العرض، سندويتش مجاناً"))
    assert w and w[0].code == "derja_sounds_formal"
    assert set(guardrails.msa_words_in_derja("استمتعوا بهذا العرض، سندويتش مجاناً")) >= {"استمتعوا", "مجانا"}


def test_natural_derja_not_flagged():
    assert guardrails.derja_style(Texts(fr="", ar="", derja="هالويكاند كي تشري زوز بيتزا تاخو وحدة بلاش")) == []


def test_hadha_after_noun_is_derja_before_noun_is_formal():
    assert guardrails.msa_words_in_derja("العرض هذا للطلبة برك") == []
    assert guardrails.msa_words_in_derja("هذا الويكاند بيتزا تون") == ["هذا"]


def test_arabic_imperative_buy_counts_as_purchase_condition():
    # regression: "اشتر" (imperative, no final ي) was not recognised, so this clear 2+1 post was flagged
    ar = "اشتر 2 واحصل على 1 مجاناً هذا الويكند"
    w = guardrails.misleading("pizza thon 2 achetées 1 offerte ce weekend",
                              Texts(fr="", ar=ar, derja=""), Offer(title="x", discount="2+1"))
    assert w == []


def test_arabic_passive_purchase_counts_as_condition():
    ar = "احصل على غطاء هاتف مجانا مع كل هاتف يتم شراؤه هذا الأسبوع"
    assert guardrails.misleading("coque offerte avec chaque téléphone acheté",
                                 Texts(fr="", ar=ar, derja=""), Offer(title="x", discount="coque offerte")) == []


def test_exported_json_schema_is_up_to_date():
    import json
    from pathlib import Path
    exported = json.loads(Path("schema/offer.schema.json").read_text(encoding="utf-8"))
    assert exported == Offer.model_json_schema(), "re-export it with the one-liner in README (Run it)"
