"""Deterministic checks applied after the model. The model proposes, these rules decide.

1. Grounding: a price, date, discount or condition is kept only if the words it
   came from ("evidence") are really in the shop owner's input. Otherwise the field
   is emptied and marked "to complete".
2. Numbers in the generated posts must come from the input (or the resolved dates).
3. Misleading wording: superlatives and "free" when a purchase is required.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from .schema import Offer, Texts, Warning

FIELD_FR = {"price": "prix", "discount": "remise", "start_date": "date de début", "end_date": "date de fin",
            "conditions": "condition"}
LANG_FR = {"fr": "français", "ar": "arabe", "derja": "en derja"}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.translate(ARABIC_DIGITS))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("’", "'").replace(",", ".")
    return re.sub(r"\s+", " ", text).strip()


def numbers_in(text: str) -> set[float]:
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", normalize(text))}


def grounded(evidence: str | None, source: str) -> bool:
    """True if the evidence quote appears in the input (case, accents and spacing ignored)."""
    if not evidence or not evidence.strip():
        return False
    return normalize(evidence) in normalize(source)


def price_grounded(value: float, evidence: str, source: str) -> bool:
    if not grounded(evidence, source):
        return False
    nums = numbers_in(evidence)
    if not nums:  # price written in words ("بدينار و نص"): the quote itself is the proof
        return True
    # 1200 millimes == 1.2 TND
    return any(abs(n - value) < 1e-6 or abs(n / 1000 - value) < 1e-6 for n in nums)


def iso_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def apply_grounding(raw: dict, source: str) -> tuple[dict, list[str], list[Warning]]:
    """Return (offer fields, to_complete, warnings) from the raw model output."""
    to_complete: list[str] = []
    warnings: list[Warning] = []

    def dropped(field: str, value) -> None:
        warnings.append(Warning(code="not_in_input", field=field,
                                message=f"« {FIELD_FR.get(field, field)} » = {value!r} ne figure pas dans votre texte : retiré, à compléter vous-même."))

    def item(name: str) -> dict:
        return raw.get(name) or {}

    price = item("price").get("value")
    if price is not None and not price_grounded(float(price), item("price").get("evidence") or "", source):
        dropped("price", price)
        price = None

    discount = item("discount").get("value")
    if discount and not grounded(item("discount").get("evidence"), source):
        dropped("discount", discount)
        discount = None

    dates = {}
    for field in ("start_date", "end_date"):
        value = item(field).get("value")
        if value and (iso_date(value) is None or not grounded(item(field).get("evidence"), source)):
            dropped(field, value)
            value = None
        dates[field] = iso_date(value)
        if dates[field] is None:
            to_complete.append(field)

    if dates["start_date"] and dates["end_date"] and dates["start_date"] > dates["end_date"]:
        warnings.append(Warning(code="dates_inverted", field="start_date",
                                message="La date de début est après la date de fin : dates retirées, à compléter."))
        dates = {"start_date": None, "end_date": None}
        to_complete += [f for f in ("start_date", "end_date") if f not in to_complete]

    if price is None and not discount:
        to_complete.append("price")

    conditions = []
    for c in raw.get("conditions") or []:
        if grounded(c.get("evidence"), source):
            conditions.append(c["value"])
        else:
            dropped("conditions", c.get("value"))

    products = [p["name"] for p in raw.get("products") or [] if grounded(p.get("evidence"), source)]

    fields = {
        "title": (raw.get("title") or "").strip()[:120] or "Offre",
        "products": products,
        "price": price,
        "discount": discount,
        "conditions": conditions,
        **dates,
    }
    return fields, to_complete, warnings


def unsupported_numbers(texts: Texts, offer: Offer, source: str) -> list[Warning]:
    """A post must not show a number (price, %, date) the shop owner never gave."""
    allowed = numbers_in(source) | {1.0, 2.0, 3.0}  # small counts like "1 offerte" are wording, not facts
    for d in (offer.start_date, offer.end_date):
        if d:
            allowed |= {float(d.day), float(d.month), float(d.year)}
    if offer.price is not None:
        allowed |= {float(offer.price), round(offer.price * 1000)}
    out = []
    for lang, text in texts.model_dump().items():
        extra = sorted(n for n in numbers_in(text) if n not in allowed)
        if extra:
            out.append(Warning(code="number_not_in_input", field=f"texts.{lang}",
                               message=f"Le texte {LANG_FR[lang]} affiche {extra}, absent de votre texte : vérifiez-le."))
    return out


SUPERLATIVES = [
    r"\b(?:le|la|les) moins cher(?:e|s|es)?\b", r"\bmoins cher(?:e|s|es)? (?:de|en|du)\b", r"\bmeilleurs? prix\b", r"\bprix imbattables?\b",
    r"\bmeilleure? (?:de|en|du) (?:tunisie|la ville|sidi bouzid)\b", r"\bn ?°? ?1\b", r"\bnumero 1\b",
    r"\bcheapest\b", r"\bbest (?:price|in)\b", r"\bunbeatable\b", r"\bguarantee?d? lowest\b",
    r"\ba7sen\b", r"\barkhas\b", r"\bakhir soum\b",
    r"الأرخص", r"ارخص", r"أرخص", r"الأفضل في", r"أحسن سوم", r"احسن", r"أحسن",
]
FREE = [r"\bgratuite?s?\b", r"\bofferte?s?\b", r"\bfree\b", r"\bbla?ch\b", r"مجان", r"ببلاش", r"بلاش"]
# words that mean "you must pay / commit first"
PURCHASE_REQUIRED = [r"\bengagement\b", r"\bobligatoire\b", r"\bminimum\b", r"\bdes \d+", r"\ba partir de \d+",
                     r"\bd'achat\b", r"\bwith (?:any )?purchase\b", r"عند شراء", r"بشرط", r"ki techri"]
# words that state the buying condition next to "free"
BUY_WORDS = [r"\bachat", r"\bachet", r"\bcommande", r"\bminimum\b", r"\bbuy\b", r"\bpurchase", r"\border\b",
             r"\bpour \d+", r"\bavec\b", r"\bengagement\b", r"\bdes \d+", r"\ba partir de\b",
             # Arabic roots, after normalize() strips hamza: شرا (شراء، شراؤه), شتر (اشتر، اشتري، يشتري، شتريت)
             r"شرا", r"شتر", r"اشري", r"تشري", r"شريت", r"طلب", r"كوموند", r"\bcommande\b", r"مع", r"كي ", r"عند",
             r"\btechri\b", r"\bachri\b", r"\bm3a\b"]


def _any(patterns: list[str], text: str) -> bool:
    t = normalize(text)
    return any(re.search(p, t) for p in patterns)


def misleading(source: str, texts: Texts, offer: Offer) -> list[Warning]:
    out = []
    if _any(SUPERLATIVES, source) or any(_any(SUPERLATIVES, t) for t in texts.model_dump().values()):
        out.append(Warning(code="superlative", message=
                           "Superlatif invérifiable (« le moins cher », « le meilleur de Tunisie »…) : retirez-le ou prouvez-le."))
    if _any(FREE, source) and _any(PURCHASE_REQUIRED, source):
        out.append(Warning(code="free_with_purchase", message=
                           "« Gratuit » alors qu'un achat ou un engagement est obligatoire : dites la condition clairement."))
    needs_purchase = bool(offer.discount or offer.conditions)
    for lang, text in texts.model_dump().items():
        if needs_purchase and _any(FREE, text) and not _any(BUY_WORDS, text):
            out.append(Warning(code="free_without_condition", field=f"texts.{lang}", message=
                               f"Le texte {LANG_FR[lang]} dit « gratuit » sans dire qu'il faut acheter : ajoutez la condition."))
    return out


# Formal (MSA) words a Tunisian would not write in a Derja post. Normalized: hamza/alef variants folded.
MSA_IN_DERJA = ["الذي", "التي", "سوف", "لدينا", "استمتعوا", "استمتع", "تمتعوا", "يوجد", "الان",
                "مجانا", "نحن", "ايضا", "لكم", "حيث", "ذلك", "عرض خاص", "احصلوا", "احصل"]


def _fold_arabic(text: str) -> str:
    text = re.sub("[إأآا]", "ا", text)
    text = re.sub("[\u064B-\u0652]", "", text)  # tashkeel
    return text.replace("ى", "ي").replace("ة", "ه")


def msa_words_in_derja(derja: str) -> list[str]:
    words = re.findall(r"[\u0600-\u06FF]+", _fold_arabic(derja))
    text = " " + " ".join(words) + " "
    words = set(words)
    # "هذا/هذه" before a noun ("هذا العرض") is formal; after it ("العرض هذا") is everyday Tunisian.
    found = [m.group(0).split()[0] for m in re.finditer(r"(?<!\S)(?:هذا|هذه|بهذا|بهذه) ال\S+", text)]
    for w in MSA_IN_DERJA:
        fw = _fold_arabic(w)
        if (" " in fw and f" {fw} " in text) or fw in words:
            found.append(w)
    return found


def derja_style(texts: Texts) -> list[Warning]:
    found = msa_words_in_derja(texts.derja)
    if not found:
        return []
    return [Warning(code="derja_sounds_formal", field="texts.derja",
                    message=f"Le texte en derja utilise des mots d'arabe littéraire {found} : écrivez-les à la tunisienne.")]
