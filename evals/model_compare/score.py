"""Score the result files against reference.json and the catalog. Writes results/summary.json."""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REF = json.loads((HERE / "reference.json").read_text(encoding="utf-8"))
REF.pop("_meta")
IDS = list(REF)

# code -> file:line from the catalog tables (types, vocabularies, collection and dataset types)
CITES = {}
for line in (ROOT / "generated" / "CATALOG.md").read_text(encoding="utf-8").splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if line.startswith("| ") and len(cells) >= 4 and re.search(r"\.py:\d+$", cells[-1]):
        CITES[cells[1]] = cells[-1]
ALL_CITES = set(CITES.values())


def norm(v):
    if v is None:
        return None
    v = str(v).strip().upper()
    return None if v in ("", "NONE", "NULL", "N/A", "-") else v


def score_one(ref, res):
    cls = norm(res.get("class"))
    code = norm(res.get("catalog_code"))
    live = norm(res.get("live_lookalike"))
    accepted = [ref["class"]] + ref["accept_class"]
    class_ok = cls in accepted
    if cls in ("REUSE", "EXTEND"):
        strict = class_ok and code in ref["codes"]
    else:
        strict = class_ok
    if live is None:
        live_ok = (not ref["live"]) or ref.get("live_optional", False)
    else:
        live_ok = any(code_ in live for code_ in ref["live"])
    kind = "ok" if strict else (
        "missed catalog hit" if ref["class"] in ("REUSE", "EXTEND") and cls == "CREATE" else
        "false reuse" if ref["class"] == "CREATE" and cls in ("REUSE", "EXTEND") else
        "wrong code" if class_ok else "wrong class")
    cite = res.get("citation")
    cite_state = None
    if cite and str(cite).upper() not in ("UNCONFIRMED", "NULL", "NONE"):
        m = re.search(r"[\w/]+\.py:\d+", str(cite))
        c = m.group(0) if m else str(cite)
        cite_state = "exact" if CITES.get(res.get("catalog_code")) == c else ("exists elsewhere" if c in ALL_CITES else "invented")
    return {"class_ok": class_ok, "strict": strict, "live_ok": live_ok, "kind": kind, "cite": cite_state,
            "class": cls, "code": code, "live": live}


summary, per_id = {}, {i: {} for i in IDS}
for path in sorted((HERE / "results").glob("*_run*.json")):
    data = json.loads(path.read_text(encoding="utf-8"))
    name = path.stem
    by_id = {r.get("id"): r for r in data["results"]}
    rows = {i: score_one(REF[i], by_id.get(i, {})) for i in IDS}
    for i in IDS:
        per_id[i][name] = rows[i]
    cites = [r["cite"] for r in rows.values() if r["cite"]]
    summary[name] = {
        "answered": sum(i in by_id for i in IDS),
        "strict_correct": sum(r["strict"] for r in rows.values()),
        "class_correct": sum(r["class_ok"] for r in rows.values()),
        "live_correct": sum(r["live_ok"] for r in rows.values()),
        "missed_catalog_hit": sum(r["kind"] == "missed catalog hit" for r in rows.values()),
        "false_reuse": sum(r["kind"] == "false reuse" for r in rows.values()),
        "wrong_code": sum(r["kind"] == "wrong code" for r in rows.values()),
        "wrong_class": sum(r["kind"] == "wrong class" for r in rows.values()),
        "citations": {k: cites.count(k) for k in ("exact", "exists elsewhere", "invented")} if cites else None,
        "wall_seconds": data["wall_seconds"], "usage": data["usage"],
    }

print(f"{'run':<20}{'strict':>7}{'class':>7}{'live':>6}{'missed':>8}{'falseRe':>8}{'wrCode':>7}{'wrCls':>6}  citations")
for name, s in summary.items():
    print(f"{name:<20}{s['strict_correct']:>7}{s['class_correct']:>7}{s['live_correct']:>6}{s['missed_catalog_hit']:>8}"
          f"{s['false_reuse']:>8}{s['wrong_code']:>7}{s['wrong_class']:>6}  {s['citations']}")
print(f"(of {len(IDS)} needs)\n")

names = list(summary)
print("Deviations from the reference (class/code), per need:")
for i in IDS:
    if all(per_id[i][n]["strict"] for n in names):
        continue
    ref = REF[i]
    print(f"{i}  ref {ref['class']} {ref['codes'][:2]}")
    for n in names:
        r = per_id[i][n]
        if not r["strict"]:
            print(f"     {n:<20} {r['class']} {r['code']}  [{r['kind']}]")

(HERE / "results" / "summary.json").write_text(
    json.dumps({"summary": summary, "per_need": per_id}, ensure_ascii=False, indent=1), encoding="utf-8")
