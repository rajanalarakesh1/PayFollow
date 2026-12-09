"""Receivables decisions against a synthetic ledger."""
import csv
import hashlib
import io
import os
import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

LEDGER = (
    {"id": "INV-1041", "customer": "Mehta Kirana", "amount_paise": 1840000, "due": "2026-12-04"},
    {"id": "INV-1042", "customer": "Rajan Stores", "amount_paise": 3275000, "due": "2026-12-06"},
    {"id": "INV-1043", "customer": "Patel Wholesale", "amount_paise": 960000, "due": "2026-12-03"},
    {"id": "INV-1044", "customer": "Patel Retail", "amount_paise": 960000, "due": "2026-12-03"},
)
HISTORY = {"INV-1042": {"promised_through": "2026-12-09", "evidence": "08 Dec: भुगतान 9 दिसंबर तक कर देंगे।"}}
REVIEW_DATE = date(2026, 12, 8)
GUARD_MODEL = "fastino/gliguard-LLMGuardrails-300M"


def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def money(value):
    try:
        amount = Decimal(value.replace(",", "").strip()) * 100
        if not amount.is_finite() or not 0 < amount <= 10**12 or amount != int(amount):
            raise ValueError("Enter a positive amount with at most two decimal places.")
        return int(amount)
    except InvalidOperation as exc:
        raise ValueError("Invalid amount.") from exc


def extract(fmt, text):
    """Return typed fields from the supported synthetic document layouts."""
    hindi = bool(re.search(r"[\u0900-\u097f]", text))
    if fmt == "csv":
        rows = list(csv.DictReader(io.StringIO(text)))
        expected = {"date", "payer", "amount_inr", "utr", "reference"}
        if len(rows) != 1 or set(rows[0]) != expected or any(v is None for v in rows[0].values()):
            raise ValueError("Use a one-row UPI CSV with the supplied sample headers.")
        row = rows[0]
        if not re.fullmatch(r"[0-9]{12}", row["utr"].strip()):
            raise ValueError("Expected a 12-digit UTR.")
        return {"language": "hi" if hindi else "en", "type": "payment", "customer": row["payer"],
                "reference": row["reference"], "amount_paise": money(row["amount_inr"]),
                "utr": row["utr"].strip(), "transaction_date": date.fromisoformat(row["date"]).isoformat(),
                "due": None, "promise": None}
    pattern = {
        "customer": r"^(?:customer|ग्राहक)\s*:\s*(.+)$",
        "reference": r"^(?:invoice|चालान)\s*:\s*(.+)$",
        "amount": r"^(?:amount|राशि)\s*:\s*(?:₹|INR\s*)?([\d,.]+)\s*$",
        "due": r"^(?:due|देय)\s*:\s*(\d{4}-\d{2}-\d{2})\s*$",
        "promise": r"(?:will pay by|तक भुगतान|भुगतान की तारीख\s*:)\s*(\d{4}-\d{2}-\d{2})",
    }
    values = {}
    for key, expression in pattern.items():
        match = re.search(expression, text, re.IGNORECASE | re.MULTILINE)
        values[key] = match[1].strip() if match else None
    reference = values["reference"]
    if not reference:
        match = re.search(r"\b(?:inv|bill)[\s#-]*(\d{4})\b", text, re.IGNORECASE)
        reference = match[1] if match else None
    dispute = bool(re.search(r"\b(dispute|wrong quantity)\b|मात्रा गलत|विवाद", text, re.IGNORECASE))
    return {"language": "hi" if hindi else "en", "type": "invoice" if fmt == "pdf" else "message",
            "customer": values["customer"], "reference": reference,
            "amount_paise": money(values["amount"]) if values["amount"] else None,
            "utr": None, "transaction_date": None, "dispute": dispute,
            "due": date.fromisoformat(values["due"]).isoformat() if values["due"] else None,
            "promise": date.fromisoformat(values["promise"]).isoformat() if values["promise"] else None}


def match_ledger(record):
    ref = normalize(record["reference"] or "")
    ref = re.sub(r"^(?:invoice|inv|bill)(?=\d)", "", ref)
    customer = normalize(record["customer"] or "")
    candidates = []
    for entry in LEDGER:
        exact = bool(ref and ref == normalize(entry["id"]).removeprefix("inv"))
        name = normalize(entry["customer"])
        name_score = SequenceMatcher(None, customer, name).ratio() if customer else 0
        if len(customer) >= 4 and name.startswith(customer):
            name_score = max(.82, name_score)
        if exact:
            score = .99 if not customer or name_score >= .72 else .60
        elif ref:
            score = min(name_score, .75)
        else:
            score = name_score
        candidates.append({"invoice_id": entry["id"], "score": round(score, 2),
                           "reference_exact": exact})
    candidates.sort(key=lambda candidate: candidate["score"], reverse=True)
    best, second = candidates[:2]
    accepted = best["score"] >= .86 and best["score"] - second["score"] >= .12
    return {"invoice_id": best["invoice_id"] if accepted else None, "confidence": best["score"],
            "method": "Reference and name similarity; score is heuristic", "candidates": candidates[:3]}


def guard_sie(message):
    from sie_sdk import SIEClient
    key = os.getenv("SIE_API_KEY")
    endpoint = os.getenv("SIE_BASE_URL") or ("https://api.superlinked.com" if key else "")
    if not endpoint:
        return {"status": "unavailable", "model": GUARD_MODEL}
    try:
        client = SIEClient(endpoint, api_key=key or None, timeout_s=120)
        answer = client.extract(GUARD_MODEL, {"text": message}, labels=["safe", "unsafe"])
        scores = {item["label"]: float(item["score"]) for item in answer.get("classifications", [])
                  if item["label"] in {"safe", "unsafe"}}
        allowed = scores.get("safe", 0) >= .5 and scores.get("safe", 0) > scores.get("unsafe", 0)
        return {"status": "passed" if allowed else "blocked", "model": GUARD_MODEL, "scores": scores}
    except Exception as exc:
        return {"status": "unavailable", "model": GUARD_MODEL, "error_type": type(exc).__name__}


def localized(record, english, hindi):
    return hindi if record["language"] == "hi" else english


def process(fmt, text, guard=guard_sie):
    record = extract(fmt, text)
    match = match_ledger(record)
    entry = next((row for row in LEDGER if row["id"] == match["invoice_id"]), None)
    history = HISTORY.get(entry["id"], {}) if entry else {}
    promise = max(value for value in (record["promise"], history.get("promised_through"), "") if value is not None)
    message = None
    if entry is None:
        action, reason = "ask_for_reference", "No unique ledger match passed the confidence and margin thresholds."
        message = localized(record, "Could you share the invoice number so we can check the correct account?",
                            "कृपया चालान नंबर भेजें, ताकि हम सही खाते की जाँच कर सकें।")
    elif record["type"] == "payment":
        exact_payment = (record["amount_paise"] == entry["amount_paise"] and
                         date.fromisoformat(record["transaction_date"]) <= REVIEW_DATE and
                         match["candidates"][0]["reference_exact"])
        if exact_payment:
            action, reason = "reconcile_payment", "The UTR row has an exact invoice reference and matches the outstanding balance."
            message = localized(record, f"We found the payment for {entry['id']}. It is ready for account review.",
                                f"{entry['id']} का भुगतान मिल गया है। यह खाते की जाँच के लिए तैयार है।")
        else:
            action, reason = "hold_payment", "The payment date, invoice reference, or amount requires manual verification."
    elif record.get("dispute"):
        action, reason = "hold_dispute", "The customer disputed the invoice. Pause collections for review."
    elif promise and date.fromisoformat(promise) >= REVIEW_DATE:
        action, reason = "hold_promise", f"The payment promise is open through {promise}."
    elif ((record["due"] and record["due"] != entry["due"]) or
          (record["amount_paise"] and record["amount_paise"] != entry["amount_paise"])):
        action, reason = "hold_mismatch", "The source amount or due date differs from the ledger."
    elif date.fromisoformat(entry["due"]) >= REVIEW_DATE:
        action, reason = "hold_not_due", "The invoice is not overdue."
    elif record["type"] == "message" and not record["promise"] and not re.search(
        r"\breceived\b|मिल गया", text, re.IGNORECASE
    ):
        action, reason = "hold_message", "The message intent is unclear. Review it before contacting the customer."
    else:
        action, reason = "draft_reminder", "The invoice is overdue with no active promise or dispute."
        amount = f"{Decimal(entry['amount_paise']) / 100:,.2f}"
        message = localized(record, f"Hello, {entry['id']} has an outstanding balance of INR {amount}. Could you confirm your expected payment date?",
                            f"नमस्ते, {entry['id']} की ₹{amount} राशि बकाया है। कृपया भुगतान की तारीख बताएं।")
    guard_result = guard(message) if message else {"status": "not_applicable"}
    return {"input_format": fmt, "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "source_excerpt": text[:450], "extracted": record, "match": match, "ledger_record": entry,
            "history": history, "action": action, "reason": reason, "draft_message": message,
            "guard": guard_result, "ready_for_approval": bool(message and guard_result["status"] == "passed"),
            "review_date": REVIEW_DATE.isoformat(), "state": "proposed", "delivery": "simulated"}
