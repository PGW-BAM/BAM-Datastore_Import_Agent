"""Probe the chat endpoint for mistral-large-4 (no project data is sent)."""
import json
import os
import time
import urllib.error
import urllib.request

KEY = os.environ["REQUESTY_API_KEY"]
BASE = os.environ.get("REQUESTY_BASE_URL", "https://router.eu.requesty.ai/v1")


def post(body):
    req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, r.read().decode("utf-8", "replace"), time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t


MSGS = [
    {"role": "system", "content": 'Reply with JSON only: {"choice": "<option key>"}.'},
    {"role": "user", "content": "The API returns 500 on every call. Which team?\nOptions:\n- billing\n- engineering\n- support"},
]
VARIANTS = {
    "max200 + json_object": {"max_tokens": 200, "response_format": {"type": "json_object"}, "temperature": 0},
    "max2000 + json_object": {"max_tokens": 2000, "response_format": {"type": "json_object"}, "temperature": 0},
    "plain": {},
    "reasoning_effort low": {"max_tokens": 2000, "reasoning_effort": "low"},
}
for name, extra in VARIANTS.items():
    status, text, dt = post({"model": "mistral/mistral-large-4", "messages": MSGS, **extra})
    print(f"=== {name} -> HTTP {status} in {dt:.1f} s")
    print(text[:900])
    print()
