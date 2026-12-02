"""Probe how Requesty exposes azure/decision-1 (no project data is sent)."""
import json
import os
import urllib.error
import urllib.request

KEY = os.environ["REQUESTY_API_KEY"]
BASE = os.environ.get("REQUESTY_BASE_URL", "https://router.eu.requesty.ai/v1")
MODEL = "azure/decision-1@swedencentral"

STATE = "The API returns 500 on every call."
QUESTIONS = {
    "team": {
        "type": "choice",
        "instructions": "Which team should handle this ticket?",
        "criteria": {
            "billing": "Charges, invoices, and refunds",
            "engineering": "Bugs, errors, and outages",
            "support": "How-to and account questions",
        },
    }
}


def post(path, body):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, repr(e)


VARIANTS = {
    "A chat, messages only": ("/chat/completions", {
        "model": MODEL,
        "messages": [{"role": "user", "content": STATE + "\nWhich team should handle this ticket? Options: billing, engineering, support."}],
    }),
    "B chat, state+questions top-level": ("/chat/completions", {
        "model": MODEL, "state": STATE, "questions": QUESTIONS,
    }),
    "C chat, messages + state+questions": ("/chat/completions", {
        "model": MODEL, "messages": [{"role": "user", "content": STATE}],
        "state": STATE, "questions": QUESTIONS,
    }),
    "D chat, decision request as JSON message": ("/chat/completions", {
        "model": MODEL,
        "messages": [{"role": "user", "content": json.dumps({"state": STATE, "questions": QUESTIONS})}],
    }),
    "E /decisions": ("/decisions", {"model": MODEL, "state": STATE, "questions": QUESTIONS}),
    "F /systemone": ("/systemone", {"model": MODEL, "state": STATE, "questions": QUESTIONS}),
}

for name, (path, body) in VARIANTS.items():
    status, text = post(path, body)
    print(f"=== {name} -> HTTP {status}")
    print(text[:1500])
    print()
