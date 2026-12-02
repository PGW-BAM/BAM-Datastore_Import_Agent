"""Probe how many choice options decision-1 accepts (uses public catalog rows as options)."""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

KEY = os.environ["REQUESTY_API_KEY"]
BASE = os.environ.get("REQUESTY_BASE_URL", "https://router.eu.requesty.ai/v1")
MODEL = "azure/decision-1@swedencentral"
ROOT = Path(__file__).resolve().parents[2]

rows = []
in_props = False
for line in (ROOT / "generated" / "CATALOG.md").read_text(encoding="utf-8").splitlines():
    if line.startswith("## PropertyType index"):
        in_props = True
        continue
    if in_props and line.startswith("| ") and not line.startswith("| Property code") and not line.startswith("|---"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4:
            rows.append(cells[:4])

real = [r for r in rows if r[1] == "REAL"]
print("property rows:", len(rows), "| REAL rows:", len(real))


def post(body):
    req = urllib.request.Request(
        BASE + "/decisions", data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


need = "Preload force during installation of the specimen in the testing machine [kN]. Data type REAL."
for n in [int(a) for a in sys.argv[1:]] or [50, 150, len(real)]:
    subset = real[:n]
    # make sure the interesting candidate is inside every subset
    if not any(r[0] == "CREEP_TEST_PRELOAD" for r in subset):
        subset = subset[:-1] + [r for r in real if r[0] == "CREEP_TEST_PRELOAD"]
    criteria = {r[0]: f"used by {r[3]}" for r in subset}
    criteria["NONE"] = "No existing property fits; a new property is needed"
    body = {
        "model": MODEL,
        "state": "A lab needs a property in its research data model: " + need,
        "questions": {"match": {
            "type": "choice",
            "instructions": "Which existing catalog property stores exactly this value? Choose NONE if no property fits.",
            "criteria": criteria}},
    }
    status, text = post(body)
    print(f"--- {len(criteria)} options -> HTTP {status}")
    try:
        data = json.loads(text)
        ans = data["answers"]["match"]
        top = sorted(ans["probabilities"].items(), key=lambda kv: -kv[1])[:5]
        print("choice:", ans["choice"], "| usage:", data.get("usage"))
        for k, v in top:
            print(f"   {v:.4f}  {k}")
    except Exception:  # noqa: BLE001
        print(text[:600])
