"""HTTP service + the shop owner's screen (static/index.html)."""
from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from . import guardrails, llm, store  # noqa: E402
from .schema import ApproveRequest, GenerateRequest, Proposal  # noqa: E402

app = FastAPI(title="ByMap offer copilot")
STATIC = Path(__file__).parent / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/offers/generate", response_model=Proposal)
def generate(req: GenerateRequest):
    try:
        proposal = llm.propose(req)
    except Exception as e:  # model or network down: say so, never fake a proposal
        raise HTTPException(502, f"Modèle indisponible, réessayez : {e}") from e
    proposal.record_id = store.save_draft(req.shop.model_dump(), req.text, proposal.model_dump(mode="json"))
    return proposal


def missing_fields(body: ApproveRequest) -> list[str]:
    o = body.offer
    missing = []
    if o.price is None and not o.discount:
        missing.append("prix ou remise")
    if o.start_date is None:
        missing.append("date de début")
    if not all(body.texts.model_dump().values()):
        missing.append("textes à publier")
    return missing


@app.post("/api/offers/{record_id}/approve")
def approve(record_id: int, body: ApproveRequest):
    rec = store.get(record_id)
    if not rec:
        raise HTTPException(404, "Offre inconnue")
    if rec["status"] != "draft":
        raise HTTPException(409, "Offre déjà validée")
    if missing := missing_fields(body):
        raise HTTPException(422, {"error": "fields_to_complete", "fields": missing})
    # re-check the edited version: the shop owner can type misleading words too
    warnings = guardrails.misleading(rec["input_text"], body.texts, body.offer)
    if warnings and not body.acknowledge_warnings:
        raise HTTPException(422, {"error": "warnings_not_acknowledged",
                                  "warnings": [w.model_dump() for w in warnings]})
    store.approve(record_id, body.model_dump(mode="json"))
    return {"id": record_id, "status": "approved"}


@app.get("/api/offers")
def history():
    return store.list_records()


@app.get("/api/offers/{record_id}")
def detail(record_id: int):
    rec = store.get(record_id)
    if not rec:
        raise HTTPException(404, "Offre inconnue")
    return rec
