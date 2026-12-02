"""Compare a generative model and a decision model on the masterdata matching step.

Conditions
  decision      azure/decision-1: per need, fixed answer options taken from the catalog
  mistral_same  mistral-large-4 with exactly the same per-need questions and options
  mistral_full  mistral-large-4, one call with the whole CATALOG.md, free JSON answer

Usage:  python run_compare.py <condition> <run-number>
Needs:  REQUESTY_API_KEY (and optionally REQUESTY_BASE_URL)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KEY = os.environ["REQUESTY_API_KEY"]
BASE = os.environ.get("REQUESTY_BASE_URL", "https://router.eu.requesty.ai/v1")
DECISION_MODEL = "azure/decision-1@swedencentral"
CHAT_MODEL = "mistral/mistral-large-4"
MAX_OPTIONS = 255
NONE = "NONE"

USAGE = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0}


# ---------------------------------------------------------------- catalog
def parse_catalog():
    sections, current = {}, None
    for line in (ROOT / "generated" / "CATALOG.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].split(" (")[0].strip()
            sections[current] = []
        elif current and line.startswith("| ") and not line.startswith("|---"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            sections[current].append(cells)
    return {k: v[1:] for k, v in sections.items()}  # drop header rows


CAT = parse_catalog()


def catalog_options(entity):
    """Deterministic candidate set per kind: the complete catalog section (no retrieval)."""
    kind = entity["kind"]
    if kind in ("object_type", "inventory_type"):
        rows = CAT["ObjectTypes"] + CAT["ExperimentalSteps"]
        return {r[1]: f"class {r[0]}, parent {r[2]}" for r in rows}
    if kind == "collection_type":
        return {r[1]: f"class {r[0]}" for r in CAT["CollectionTypes"]}
    if kind == "dataset_type":
        return {r[1]: f"class {r[0]}, parent {r[2]}" for r in CAT["DatasetTypes"]}
    if kind == "vocabulary":
        return {r[1]: f"terms {r[2]}" for r in CAT["VocabularyTypes"]}
    if kind == "property":  # only rule-based filter: same data type
        rows = [r for r in CAT["PropertyType index"] if r[1] == entity["data_type"]]
        return {r[0]: (f"vocabulary {r[2]}; " if r[2] else "") + f"used by {r[3]}" for r in rows}
    raise ValueError(kind)


# live-only entities on dev1 (generated/live/dev1_inventory.md, section 2)
LIVE_TYPES = {
    "TEST_SPECIMEN": "specimen: original id, internal designation, sheet origin, weld geometry, ISO 5817 class, final designation",
    "PRE_QUALITY_CHECK": "step: inspector, date, gross weld defects, angular distortion, edge misalignment, straightened",
    "CHAMFERING_GRINDING": "step: weld modifications",
    "SPECIMEN_RECORDING": "step: used instrument (3D recording of the specimen)",
    "WELD_ANALYSIS": "step: analysis rating C56/B90/B125",
    "SERIES_ASSIGNMENT": "step: randomization date",
    "TEST_SETUP_GEOMETRY": "step: specimen thickness and width at positions 1-3, averages",
    "MONITORING_APPLICATION": "step: strain gauge, adhesive, crack luminescence, camera system, distances",
    "AMPLIFIER_TEST_BENCH_SETTINGS": "step: IMC amplifier, sampling frequency, recording mode, channels",
    "INSTALLATION_STRESS_MEASUREMENT": "step: pre-load force",
    "CYCLIC_FATIGUE_TEST": "step: marker loads active, stop reason, fatigue test bench",
    "DATA_EVALUATION": "step: final gross cycles, final net cycles, cycles at 10 percent strain gauge deviation",
    "FRACTURE_SURFACE_ANALYSIS": "step: used camera, used microscope",
    "STRAIN_GAUGE_TYPE": "inventory type for strain gauges",
    "CONSUMABLE_TYPE": "inventory type for consumables such as adhesive or crack luminescence set",
    "INSTRUMENT_DUMMY": "inventory type for instruments and machines",
}
LIVE_VOCABS = {
    "WELD_GEOMETRY": "BUTT_WELD, CRUCIFORM_WELD",
    "ISO_5817_CLASS": "B, C, D",
    "WELD_ANALYSIS_RATING": "C56, B90, B125",
    "STOP_REASON": "TOTAL_FRACTURE, CRACK_DETECTION, DEFINED_CYCLES, MANUAL_STOP",
    "DATA_RECORDING_MODE": "FULL_SIGNAL, PEAK_COUNTER, PEAK_VALLEY",
    "STEP_STATUS": "PLANNED, IN_PROGRESS, DONE",
}
LIVE_PROPS = {
    "TEST_SPECIMEN": ["ORIGINAL_ID", "INTERNAL_DESIGNATION", "SHEET_ORIGIN", "WELD_GEOMETRY_PROP", "ISO_5817_CLASS_PROP", "FINAL_DESIGNATION"],
    "PRE_QUALITY_CHECK": ["INSPECTOR", "DATE_OF_INSPECTION", "GROSS_WELD_DEFECTS", "INITIAL_ANGULAR_DISTORTION", "FINAL_ANGULAR_DISTORTION", "INITIAL_EDGE_MISALIGNMENT", "FINAL_EDGE_MISALIGNMENT", "WAS_STRAIGHTENED"],
    "CHAMFERING_GRINDING": ["WELD_MODIFICATIONS"],
    "SPECIMEN_RECORDING": ["USED_INSTRUMENT"],
    "WELD_ANALYSIS": ["ANALYSIS_RATING"],
    "SERIES_ASSIGNMENT": ["RANDOMIZATION_DATE"],
    "TEST_SETUP_GEOMETRY": ["SPECIMEN_THICKNESS_POS_1_3", "AVG_SPECIMEN_THICKNESS", "SPECIMEN_WIDTH_POS_1_3", "AVG_SPECIMEN_WIDTH"],
    "MONITORING_APPLICATION": ["APPLICATION_TIMESTAMP", "USED_STRAIN_GAUGE_TYPE", "USED_ADHESIVE_TYPE", "USED_CRACK_LUMINESCENCE_TYPE", "CAMERA_SYSTEM", "DMS_DISTANCE_TO_WELD", "DMS_DISTANCE_TO_EDGE"],
    "AMPLIFIER_TEST_BENCH_SETTINGS": ["IMC_MEASUREMENT_AMPLIFIER", "SAMPLING_FREQUENCY", "DATA_RECORDING_MODE_PROP", "RECORDED_CHANNELS"],
    "INSTALLATION_STRESS_MEASUREMENT": ["PRE_LOAD_FORCE"],
    "CYCLIC_FATIGUE_TEST": ["MARKER_LOADS_ACTIVE", "STOP_REASON_PROP", "FATIGUE_TEST_BENCH"],
    "DATA_EVALUATION": ["FINAL_GROSS_CYCLES", "FINAL_NET_CYCLES", "CYCLES_AT_10_PERCENT_SG_DEVIATION"],
    "FRACTURE_SURFACE_ANALYSIS": ["USED_CAMERA", "USED_MICROSCOPE"],
    "all step types": ["OPERATOR", "STEP_ORDER", "STATUS"],
}
LIVE_DATASETS = ["REWORK_PROTOCOL", "SPECIMEN_PHOTOS", "3D_SCAN_RAW", "WELD_ANALYSIS_EVAL", "RANDOMIZATION_CODE",
                 "STRAIN_GAUGE_POSITION_DRAWING", "SETUP_PHOTO", "BENDING_MOMENT_RAW", "RAW_CONVERSION_SCRIPT",
                 "LOAD_PROGRAM_EXCEL", "FATIGUE_MESS_RAW", "MONITORING_IMAGES", "EVALUATION_PLOTS",
                 "CLEANED_DATA_TABULAR", "MACRO_FRACTURE_PHOTOS", "MICROSCOPE_CRACK_IMAGES", "BEACH_MARK_EVALUATION_EXCEL"]


def live_options(entity):
    kind = entity["kind"]
    if kind in ("object_type", "inventory_type"):
        return dict(LIVE_TYPES)
    if kind == "collection_type":
        return {"TEST_SERIES": "collection type for a test series"}
    if kind == "dataset_type":
        return {c: "legacy dataset type" for c in LIVE_DATASETS}
    if kind == "vocabulary":
        return {k: f"terms {v}" for k, v in LIVE_VOCABS.items()}
    return {p: f"property on {t}" for t, props in LIVE_PROPS.items() for p in props}


# ---------------------------------------------------------------- http
def post(path, body, timeout=600):
    data = json.dumps(body).encode()
    for attempt in range(6):
        req = urllib.request.Request(BASE + path, data=data, headers={
            "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read().decode("utf-8", "replace"))
            USAGE["calls"] += 1
            USAGE["seconds"] += time.time() - t0
            u = out.get("usage") or {}
            USAGE["input_tokens"] += u.get("input_tokens", u.get("prompt_tokens", 0)) or 0
            USAGE["output_tokens"] += u.get("output_tokens", u.get("completion_tokens", 0)) or 0
            return out
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"HTTP {e.code}: {text[:500]}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 5:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(repr(e)) from None


def post_stream(body, timeout=900):
    """Streaming chat call (long answers would otherwise hit the gateway timeout). Returns (text, finish_reason)."""
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    last = None
    for attempt in range(4):
        req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
        t0 = time.time()
        try:
            parts, finish = [], None
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line[5:])
                    for c in chunk.get("choices") or []:
                        parts.append((c.get("delta") or {}).get("content") or "")
                        finish = c.get("finish_reason") or finish
                    u = chunk.get("usage") or {}
                    if u:
                        USAGE["input_tokens"] += u.get("prompt_tokens", 0) or 0
                        USAGE["output_tokens"] += u.get("completion_tokens", 0) or 0
            USAGE["calls"] += 1
            USAGE["seconds"] += time.time() - t0
            return "".join(parts), finish
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = repr(e)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(last)


# ---------------------------------------------------------------- backends
def ask_decision(state, instructions, criteria):
    out = post("/decisions", {"model": DECISION_MODEL, "state": state, "questions": {
        "q": {"type": "choice", "instructions": instructions, "criteria": criteria}}})
    a = out["answers"]["q"]
    return a["choice"], a["probabilities"]


def ask_chat(state, instructions, criteria):
    options = "\n".join(f"- {k}: {v}" for k, v in criteria.items())
    out = post("/chat/completions", {
        "model": CHAT_MODEL, "temperature": 0, "max_tokens": 4000,  # the model reasons before it answers
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You answer a single multiple-choice question. Reply with JSON only: {\"choice\": \"<one option key exactly as given>\"}."},
            {"role": "user", "content": f"{state}\n\nQuestion: {instructions}\n\nOptions:\n{options}"},
        ]})
    text = out["choices"][0]["message"].get("content") or ""
    try:
        choice = str(json.loads(text).get("choice", "")).strip()
    except json.JSONDecodeError:
        choice = text.strip()
    if choice not in criteria:
        choice = f"INVALID:{choice[:60]}"
    return choice, None


# ---------------------------------------------------------------- per-need pipeline
CODE_Q = {
    "object_type": "Which existing catalog type should be used for this, either as it is or as the parent of a new, more specific type? Choose NONE if no catalog type is related.",
    "inventory_type": "Which existing catalog type should this inventory entry be created as? Choose NONE if no catalog type fits.",
    "collection_type": "Which existing catalog collection type should be used for this? Choose NONE if none fits.",
    "dataset_type": "Which existing catalog dataset type should this file be stored as? Choose NONE if none fits.",
    "vocabulary": "Which existing catalog vocabulary covers this need, possibly after adding a few terms? Choose NONE if no vocabulary fits and a new one is needed.",
    "property": "Which existing catalog property stores exactly this value (same meaning)? Choose NONE if no property fits and a new one is needed.",
}
CLASS_CRITERIA = {
    "REUSE": "The existing catalog entry can be used exactly as it is; nothing new has to be defined",
    "EXTEND": "The existing catalog entry is the right one but a few terms or properties have to be added to it",
    "CREATE": "The existing catalog entry is only a parent or a similar entry; a new, specific entry has to be defined",
}


def describe(entity):
    text = f"A materials testing lab needs the following {entity['kind'].replace('_', ' ')} in its openBIS research data model: {entity['need']}"
    if entity.get("terms_needed"):
        text += " Terms needed: " + ", ".join(entity["terms_needed"]) + "."
    if entity.get("data_type"):
        text += f" Data type: {entity['data_type']}."
    return text


def pick(ask, state, instructions, options, none_text):
    """Single choice over all options; a two-round tournament if there are more than MAX_OPTIONS."""
    keys = list(options)
    size = MAX_OPTIONS - 1
    if len(keys) <= size:
        crit = {k: options[k] for k in keys}
        crit[NONE] = none_text
        return ask(state, instructions, crit)
    finalists = []
    for i in range(0, len(keys), size):
        chunk = {k: options[k] for k in keys[i:i + size]}
        chunk[NONE] = none_text
        choice, probs = ask(state, instructions, chunk)
        if probs:
            finalists += [k for k, _ in sorted(probs.items(), key=lambda kv: -kv[1]) if k != NONE][:3]
        elif choice in options:
            finalists.append(choice)
    if not finalists:
        return NONE, None
    crit = {k: options[k] for k in dict.fromkeys(finalists)}
    crit[NONE] = none_text
    return ask(state, instructions, crit)


def run_entity(entity, ask):
    state = describe(entity)
    kind = entity["kind"]
    res = {"id": entity["id"]}
    try:
        code, probs = pick(ask, state, CODE_Q[kind], catalog_options(entity),
                           "No existing catalog entry fits; something new has to be defined")
        res["catalog_code"] = None if code == NONE else code
        if probs:
            res["code_probs"] = {k: round(v, 4) for k, v in sorted(probs.items(), key=lambda kv: -kv[1])[:4]}
        if code == NONE or code.startswith("INVALID"):
            res["class"] = "CREATE"
        else:
            row = catalog_options(entity)[code]
            allowed = ["REUSE", "CREATE"] if kind in ("property", "dataset_type", "collection_type") else ["REUSE", "EXTEND", "CREATE"]
            cls, cprobs = ask(f"{state}\nSelected catalog entry: {code} ({row}).",
                              "What has to happen so that the need is met with this catalog entry?",
                              {k: CLASS_CRITERIA[k] for k in allowed})
            res["class"] = cls
            if cprobs:
                res["class_probs"] = {k: round(v, 4) for k, v in cprobs.items()}
        live, lprobs = ask(state, "The lab's running system already contains self-made entries that are not part of the catalog. Which of them was made for exactly this need? Choose NONE if none.",
                           {**live_options(entity), NONE: "None of these entries was made for this need"})
        res["live_lookalike"] = None if live == NONE else live
        if lprobs:
            res["live_probs"] = {k: round(v, 4) for k, v in sorted(lprobs.items(), key=lambda kv: -kv[1])[:3]}
    except RuntimeError as e:
        res["error"] = str(e)
    return res


# ---------------------------------------------------------------- full-catalog condition
FULL_SYSTEM = """You are a masterdata gap analyst for openBIS at BAM. You get (1) the catalog of the standard
masterdata (bam-masterdata), (2) an inventory of self-made, non-standard entries on the live instance and
(3) a list of needs from a lab. For every need decide:

- REUSE: an existing catalog entry fits as it is.
- EXTEND: an existing catalog entry is the right one but needs a few additional terms or properties.
- CREATE: no catalog entry fits; a new one must be defined. For a new type give the catalog parent type as catalog_code.

Rules: the standard is the catalog. Entries that exist only on the live instance must never be classified as
REUSE; report them in live_lookalike instead. A property may only be reused if meaning and data type match.
Cite file:line exactly as given in the catalog row of catalog_code (for properties: the row of the defining
class). Never invent line numbers; write UNCONFIRMED if unsure.

Answer with JSON only:
{"results": [{"id": "...", "class": "REUSE|EXTEND|CREATE", "catalog_code": "<code or null>",
"citation": "<file:line, UNCONFIRMED or null>", "live_lookalike": "<live code or null>", "reason": "<one sentence>"}]}"""


def run_full(entities):
    catalog = (ROOT / "generated" / "CATALOG.md").read_text(encoding="utf-8")
    inventory = (ROOT / "generated" / "live" / "dev1_inventory.md").read_text(encoding="utf-8")
    inventory = inventory.split("## 4.")[0]  # state before the pipeline run only
    text, finish = post_stream({
        "model": CHAT_MODEL, "temperature": 0, "max_tokens": 32000,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": FULL_SYSTEM},
            {"role": "user", "content": f"# CATALOG\n{catalog}\n\n# LIVE INVENTORY\n{inventory}\n\n# NEEDS\n{json.dumps(entities, ensure_ascii=False, indent=1)}"},
        ]})
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        results = json.loads(text[start:end])["results"]
    except (ValueError, KeyError):
        return [{"id": "_parse_error", "error": f"finish={finish}; " + text[:2000]}]
    return results


# ---------------------------------------------------------------- main
def main():
    condition, run = sys.argv[1], sys.argv[2]
    entities = json.loads((HERE / "entities.json").read_text(encoding="utf-8"))
    t0 = time.time()
    if condition == "mistral_full":
        results = run_full(entities)
    else:
        ask = ask_decision if condition == "decision" else ask_chat
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda e: run_entity(e, ask), entities))
    out = {"condition": condition, "run": run, "wall_seconds": round(time.time() - t0, 1),
           "usage": USAGE, "results": results}
    (HERE / "results").mkdir(exist_ok=True)
    path = HERE / "results" / f"{condition}_run{run}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    errors = [r for r in results if "error" in r]
    print(f"{condition} run {run}: {len(results)} results, {len(errors)} errors, {out['wall_seconds']} s, usage {USAGE}")
    for r in errors[:3]:
        print("  ERROR", r["id"], r["error"][:300])


if __name__ == "__main__":
    main()
