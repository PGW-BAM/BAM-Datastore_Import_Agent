"""Candidate search over the bam-masterdata catalog (stage 1 of masterdata matching).

Users rarely know the exact catalog term. For every need (a data item, an instrument, a file, a
vocabulary, a workflow step) this script returns the top-k catalog entries that could fit, so that the
gap-analyzer only has to *judge* a short list instead of *finding* entries in a 2 MB catalog.

Deterministic, standard library only. Scoring = word-level BM25 (exact words, EN and DE halves of the
bilingual descriptions) + character-trigram cosine (typos, compounds, inflection), then small factors
for data-type compatibility, unit agreement and how widely the entry is already used (harmonisation).

Usage
  python tools/catalog_candidates.py query "Lastspielzahl bis Bruch" --kind property [--data-type INTEGER]
  python tools/catalog_candidates.py design generated/<stem>/design.json -o generated/<stem>/candidates.json
  python tools/catalog_candidates.py requirements generated/<stem>/requirements.json [-o out.json]
  python tools/catalog_candidates.py entities evals/model_compare/entities.json [-o out.json]

Kinds: property, vocabulary, object_type, inventory_type, dataset_type, collection_type.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "generated" / "catalog.json"

POOL_OF_KIND = {
    "property": "property",
    "vocabulary": "VocabularyType",
    "object_type": "ObjectType",
    "inventory_type": "ObjectType",
    "dataset_type": "DatasetType",
    "collection_type": "CollectionType",
}

# requirements.json data-item kinds -> openBIS data types
DATA_TYPE_OF_ITEM_KIND = {
    "real": "REAL", "float": "REAL", "number": "REAL", "integer": "INTEGER", "int": "INTEGER",
    "boolean": "BOOLEAN", "bool": "BOOLEAN", "timestamp": "TIMESTAMP", "datetime": "TIMESTAMP",
    "date": "DATE", "text": "VARCHAR", "string": "VARCHAR", "multiline": "MULTILINE_VARCHAR",
    "choice": "CONTROLLEDVOCABULARY", "vocabulary": "CONTROLLEDVOCABULARY", "object": "OBJECT",
}
TYPE_FAMILY = {
    "REAL": "num", "INTEGER": "num", "VARCHAR": "text", "MULTILINE_VARCHAR": "text", "XML": "text",
    "HYPERLINK": "text", "TIMESTAMP": "time", "DATE": "time", "BOOLEAN": "bool",
    "CONTROLLEDVOCABULARY": "vocab", "OBJECT": "object", "SAMPLE": "object",
}

STOPWORDS = set("""
a an the of for to in on at by with and or is are be as from into this that these those it its
which who what when where per via used use using e g eg i ie one each all any not no yes only own
der die das des dem den ein eine einer eines einem einen und oder ist sind im in am an auf aus bei
mit nach von vor zu zum zur fuer fur ueber uber unter als wie wird werden je pro sowie bzw z b zb
""".split())

UMLAUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})
UNIT_RE = re.compile(r"\[([^\]]{1,12})\]")


# ---------------------------------------------------------------- text normalisation
def _split_camel(text: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)


WORDS: set[str] = set()  # standalone catalog words, filled by CandidateSearch (for decompounding)


def raw_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _split_camel(text or "").translate(UMLAUT).lower())


def decompound(word: str) -> list[str]:
    """Split a German compound that the catalog does not know into catalog words:
    'probendicke' -> proben, dicke; 'ermuedungsversuch' -> ermuedung, versuch (linking -s-).
    If no full split exists, keep the longest known head (the last part carries the meaning in German:
    'nahtfehler' -> fehler, 'vorkraft' -> kraft). Words the catalog knows are never split."""
    if len(word) < 7 or not WORDS or word in WORDS:
        return []
    head = None
    for i in range(3, len(word) - 3):  # shortest left part first = longest head first
        left, right = word[:i], word[i:]
        if right not in WORDS:
            continue
        for lft in (left, left[:-1] if left.endswith("s") else None):
            if lft and len(lft) >= 3 and lft in WORDS:
                return [lft, right]
        if head is None and len(right) >= 5:
            head = right
    return [head] if head else []


def tokens(text: str) -> list[str]:
    out = []
    for tok in raw_words(text):
        if tok in STOPWORDS or len(tok) < 2:
            continue
        out.append(_stem(tok))
        out.extend(_stem(p) for p in decompound(tok) if p not in STOPWORDS)
    return out


def _stem(tok: str) -> str:
    """Very light, language-agnostic suffix folding; trigrams do the rest."""
    for suf in ("ings", "ing", "ies", "es", "s", "en", "e"):
        if len(tok) > len(suf) + 3 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def trigrams(text: str) -> Counter:
    grams: Counter = Counter()
    for tok in tokens(text):
        padded = f"#{tok}#"
        for i in range(len(padded) - 2):
            grams[padded[i : i + 3]] += 1
    return grams


def units(text: str) -> set[str]:
    return {u.strip().lower().replace("°", "deg") for u in UNIT_RE.findall(text or "")}


# ---------------------------------------------------------------- catalog documents
def _short(text: str, n: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


SMALL_POOL = 25  # pools this small are returned completely
ANCESTOR_FACTOR = 0.9
GENERIC_VOCAB_USERS = 8 # vocabularies used by more types than this (BAM_ROOM, ...) say nothing about a type


def load_documents(catalog_path: Path = CATALOG) -> tuple[dict, dict]:
    cat = json.loads(catalog_path.read_text(encoding="utf-8"))
    pools: dict[str, list[dict]] = defaultdict(list)
    prop_defs: dict[str, dict] = {}
    prop_usage: dict[str, set] = defaultdict(set)
    code_of_class = {t["class"]: t["code"] for t in cat["types"]}
    vocab_terms = {t["code"]: t.get("terms") or [] for t in cat["types"] if t["root"] == "VocabularyType"}
    vocab_users: Counter = Counter()
    for t in cat["types"]:
        for vc in {p.get("vocabulary_code") for p in t.get("properties", []) if isinstance(p, dict)}:
            if vc:
                vocab_users[vc] += 1

    for t in cat["types"]:
        code, desc = t["code"], t["defs"].get("description", "")
        own_props = [p for p in t.get("properties", []) if isinstance(p, dict)]
        for p in own_props + list(t.get("inherited_properties") or []):
            if p.get("code"):
                prop_usage[p["code"]].add(code)
        for p in own_props:
            if p.get("code") and "line" in p and p["code"] not in prop_defs:
                prop_defs[p["code"]] = {**p, "file": t["file"], "defined_in": code}

        # weighted fields: identity text counts twice, descriptions once
        ident = f"{code.replace('.', ' ').replace('_', ' ')} {_split_camel(t['class'])}"
        extra = ""
        if t["root"] == "VocabularyType":
            extra = " ".join(f"{x.get('code', '').replace('_', ' ')} {x.get('label', '')} {x.get('description', '')}"
                             for x in t.get("terms", []))
        elif t["root"] == "ObjectType":
            parents = " ".join(_split_camel(c) for c in t.get("chain", [])[:-1])
            # terms of type-specific vocabularies: "adhesive" is a term of AUXILIARY_MATERIAL_TYPE,
            # which is how AUXILIARY_MATERIAL becomes findable for "Klebstoff"/"adhesive"
            own_vocabs = {p.get("vocabulary_code") for p in own_props if p.get("vocabulary_code")}
            terms = " ".join(f"{x.get('code', '').replace('_', ' ')} {x.get('description', '')}"
                             for vc in own_vocabs if vocab_users[vc] <= GENERIC_VOCAB_USERS
                             for x in vocab_terms.get(vc, []))
            extra = f"{parents} {' '.join(p.get('property_label', '') for p in own_props)} {terms}"
        ancestors = [code_of_class[c] for c in (t.get("chain") or [])[:-1] if c in code_of_class]
        pools[t["root"]].append({
            "code": code, "kind": t["root"], "file": t["file"], "line": t["line"],
            "text_ident": ident, "text_body": f"{desc} {extra}",
            "label": _split_camel(t["class"]), "description": _short(desc),
            "parent": ancestors[0] if ancestors else None, "ancestors": ancestors,
            "n_terms": len(t.get("terms") or []),
        })

    for code, p in prop_defs.items():
        ident = f"{code.replace('.', ' ').replace('_', ' ').replace('$', '')} {p.get('property_label', '')}"
        pools["property"].append({
            "code": code, "kind": "property", "file": p["file"], "line": p["line"],
            "text_ident": ident, "text_body": p.get("description", ""),
            "label": p.get("property_label", ""), "description": _short(p.get("description", "")),
            "data_type": p.get("data_type"), "vocabulary_code": p.get("vocabulary_code"),
            "defined_in": p["defined_in"], "usage": len(prop_usage[code]),
            "used_in": sorted(prop_usage[code])[:5],
        })
    meta = {"sha": cat["sha"], "commit_date": cat["commit_date"]}
    return pools, meta


# ---------------------------------------------------------------- index
class Index:
    K1, B = 1.4, 0.75

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.tf = []
        df: Counter = Counter()
        for d in docs:
            tf = Counter(tokens(d["text_ident"]) * 2 + tokens(d["text_body"]))
            self.tf.append(tf)
            df.update(tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.avglen = sum(sum(tf.values()) for tf in self.tf) / max(n, 1)
        # trigram tf-idf vectors over identity text + body (body down-weighted)
        gdf: Counter = Counter()
        raw = []
        for d in docs:
            g = trigrams(d["text_ident"])
            for k, v in trigrams(d["text_body"]).items():
                g[k] += 0.5 * v
            raw.append(g)
            gdf.update(g.keys())
        self.gidf = {g: math.log(1 + n / c) for g, c in gdf.items()}
        self.gvec = [self._norm({k: v * self.gidf[k] for k, v in g.items()}) for g in raw]

    @staticmethod
    def _norm(vec: dict) -> dict:
        s = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {k: v / s for k, v in vec.items()}

    def bm25(self, q: list[str]) -> list[float]:
        scores = []
        for tf in self.tf:
            dl = sum(tf.values())
            s = 0.0
            for t in set(q):
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (self.K1 + 1) / (f + self.K1 * (1 - self.B + self.B * dl / self.avglen))
            scores.append(s)
        return scores

    def cosine(self, text: str) -> list[float]:
        g = trigrams(text)
        qv = self._norm({k: v * self.gidf.get(k, 0.0) for k, v in g.items()})
        return [sum(w * dv.get(k, 0.0) for k, w in qv.items()) for dv in self.gvec]


class CandidateSearch:
    def __init__(self, catalog_path: Path = CATALOG):
        self.pools, self.meta = load_documents(catalog_path)
        WORDS.clear()
        WORDS.update(w for docs in self.pools.values() for d in docs
                     for w in raw_words(d["text_ident"] + " " + d["text_body"])
                     if len(w) >= 4 and w not in STOPWORDS and not w.isdigit())
        self.index = {name: Index(docs) for name, docs in self.pools.items()}

    def search(self, text: str, kind: str, k: int = 10, data_type: str | None = None) -> list[dict]:
        pool = POOL_OF_KIND[kind]
        idx = self.index[pool]
        q = tokens(text)
        bm = idx.bm25(q)
        cos = idx.cosine(text)
        top_bm = max(bm) or 1.0
        q_units = units(text)
        q_family = TYPE_FAMILY.get((data_type or "").upper())
        q_set = set(q)
        results = []
        for i, d in enumerate(idx.docs):
            score = 0.55 * bm[i] / top_bm + 0.45 * cos[i]
            if score <= 0:
                continue
            notes = []
            if pool == "property":
                fam = TYPE_FAMILY.get(d.get("data_type") or "")
                if q_family and fam and fam != q_family:
                    score *= 0.6
                    notes.append(f"data type {d['data_type']} ≠ {data_type}")
                d_units = units(d["label"] + " " + d["description"])
                if q_units and d_units:
                    if q_units & d_units:
                        score *= 1.15
                    else:
                        score *= 0.85
                        notes.append(f"unit {'/'.join(sorted(d_units))} ≠ {'/'.join(sorted(q_units))}")
                score *= 1 + 0.04 * math.log2(1 + d.get("usage", 0))
            matched = sorted(q_set & set(idx.tf[i]))
            results.append((score, i, matched, notes))
        results.sort(key=lambda r: (-r[0], idx.docs[r[1]]["code"]))

        if pool == "ObjectType":
            results = self._add_ancestors(idx, results, k)
        if len(idx.docs) <= SMALL_POOL:  # 22 dataset types, 2 collection types: show all, ranked
            seen = {r[1] for r in results}
            results += [(0.0, i, [], []) for i, d in sorted(enumerate(idx.docs), key=lambda x: x[1]["code"])
                        if i not in seen]
            k = len(idx.docs)

        out = []
        for score, i, matched, notes in results[:k]:
            d = idx.docs[i]
            row = {"code": d["code"], "score": round(score, 3), "ref": f"{d['file']}:{d['line']}",
                   "label": d["label"], "description": d["description"], "matched_words": matched}
            for key in ("data_type", "vocabulary_code", "usage", "used_in", "parent", "n_terms"):
                if d.get(key) not in (None, "", []):
                    row[key] = d[key]
            if notes:
                row["notes"] = notes
            out.append(row)
        return out

    def lookup(self, code: str, kind: str) -> dict | None:
        """Catalog entry by exact code within the pool of `kind`, shaped like a search row."""
        pools = [POOL_OF_KIND[kind]] + [p for p in self.pools if p != POOL_OF_KIND[kind]]
        for d in (d for p in pools for d in self.pools[p]):
            if d["code"] == code:
                return {"ref": f"{d['file']}:{d['line']}", **{f: d[f] for f in d if f in ENTRY_FIELDS}}
        return None

    @staticmethod
    def _add_ancestors(idx: Index, results: list, k: int) -> list:
        """A specific type that almost fits usually means: reuse its generic parent. Put each parent
        of a top-k hit right behind its best child (score x ANCESTOR_FACTOR)."""
        pos = {d["code"]: i for i, d in enumerate(idx.docs)}
        best = {r[1]: r for r in results}
        for score, i, _, _ in results[:k]:
            for anc in idx.docs[i]["ancestors"]:
                j = pos.get(anc)
                if j is None:
                    continue
                cand = (score * ANCESTOR_FACTOR, j, [], [f"generic parent of {idx.docs[i]['code']}"])
                if j not in best or best[j][0] < cand[0]:
                    best[j] = cand
        return sorted(best.values(), key=lambda r: (-r[0], idx.docs[r[1]]["code"]))


# ---------------------------------------------------------------- needs from inputs
def needs_from_requirements(req: dict) -> list[dict]:
    """Turn a workflow-style requirements.json into search needs (one per data item, choice list,
    equipment, file and workflow step)."""
    needs = []

    def add(nid, kind, text, data_type=None, context=None):
        needs.append({"id": nid, "kind": kind, "need": text, "data_type": data_type, "context": context})

    def items(prefix, data_items, ctx):
        for j, it in enumerate(data_items or [], 1):
            unit = f" [{it['unit']}]" if it.get("unit") and f"[{it['unit']}]" not in it["label"] else ""
            dt = DATA_TYPE_OF_ITEM_KIND.get((it.get("kind") or "").lower())
            if it.get("choices"):
                dt = "CONTROLLEDVOCABULARY"
                add(f"{prefix}.{j}.vocab", "vocabulary", f"{it['label']}: {', '.join(map(str, it['choices']))}",
                    context=ctx)
            add(f"{prefix}.{j}", "property", it["label"] + unit, dt, ctx)

    subj = req.get("subject") or {}
    if isinstance(subj, dict):
        add("subject", "object_type", subj.get("name", ""), context="subject")
        items("subject", subj.get("data_items"), "subject")
    for st in req.get("workflow_steps", []):
        ctx = f"step {st['no']} {st['name']}"
        add(f"step{st['no']}", "object_type", st["name"], context=ctx)
        items(f"step{st['no']}", st.get("data_items"), ctx)
        for j, f in enumerate(st.get("files") or [], 1):
            fmt = f" ({f['format']})" if f.get("format") else ""
            add(f"step{st['no']}.file{j}", "dataset_type", f["name"] + fmt, context=ctx)
    for j, inv in enumerate(req.get("inventory", []), 1):
        notes = f" - {inv['notes']}" if inv.get("notes") else ""
        add(f"inventory{j}", "inventory_type", f"{inv['name']} ({inv.get('kind', '')}){notes}", context="inventory")
    return needs


def needs_from_design(design: dict) -> list[dict]:
    """Search needs for every entity of a design.json (what the gap-analyzer classifies). Queries use
    the bilingual labels/descriptions only, never the newly invented codes."""
    needs = []

    def add(nid, kind, text, data_type=None, context=None, design_choice=None):
        needs.append({"id": nid, "kind": kind, "need": " ".join(text.split()), "data_type": data_type,
                      "context": context, "design_choice": design_choice})

    for ot in design.get("object_types", []):
        add(f"type:{ot['code']}", "object_type", f"{_split_camel(ot['class_name'])}: {ot.get('description', '')}",
            context=f"parent {ot.get('parent_class')}", design_choice=ot["code"])
        for u in ot.get("inherited_property_usage", []):
            if u.get("data_item"):
                add(f"inherited:{ot['code']}:{u['code']}", "property", u["data_item"],
                    context=ot["code"], design_choice=u["code"])
        for p in ot.get("properties", []):
            reuse = (p.get("reuse_property") or "").split(" ")[0] or None
            add(f"prop:{p['code']}", "property", f"{p.get('property_label', '')}: {p.get('description', '')}",
                p.get("data_type"), f"{ot['code']} / {p.get('section', '')}", reuse or p["code"])
    for v in design.get("vocabularies", []):
        terms = ", ".join(t.get("label", t.get("code", "")) for t in v.get("terms", [])[:15])
        add(f"vocab:{v['code']}", "vocabulary", f"{v.get('description', '')} Terms: {terms}",
            design_choice=v["code"])
    for r in design.get("reused_types", []):  # verification only: gives the agent the citation
        kind = "collection_type" if r["code"] == "COLLECTION" else "object_type"
        add(f"reused:{r['code']}:{r.get('used_as', r.get('role', ''))[:40]}", kind,
            f"{r['code'].replace('.', ' ').replace('_', ' ')}: {r.get('role', '')}", design_choice=r["code"])
    for link in design.get("inventory_links", []):
        add(f"inventory:{link['inventory']}", "inventory_type", link["inventory"],
            context=f"parent of {link.get('parent_of')}", design_choice=link.get("type_code"))
    for m in design.get("dataset_mapping", []):
        add(f"file:{m['step']}:{m['file']}", "dataset_type", f"{m['file']} ({m.get('reason', '')})",
            context=f"step {m['step']}, on {m.get('attach_to')}", design_choice=m.get("dataset_type"))
    return needs


ENTRY_FIELDS = ("ref", "label", "description", "data_type", "vocabulary_code", "usage", "parent", "n_terms")


def run_needs(search: CandidateSearch, needs: list[dict], k: int) -> dict:
    """Compact form for the gap-analyzer: every catalog entry once in `entries`, per need only
    [code, score] or [code, score, note]. Keeps the file small enough to read in one go."""
    entries: dict[str, dict] = {}
    out_needs = []
    complete = sorted({n["kind"] for n in needs
                       if len(search.pools[POOL_OF_KIND[n["kind"]]]) <= SMALL_POOL})
    for n in needs:
        rows = []
        # small pools: top-k per need, but every member is listed once in `entries` (see complete_pools)
        for c in search.search(n["need"], n["kind"], k, n.get("data_type")):
            if c["code"] not in entries:
                e = {f: c[f] for f in ENTRY_FIELDS if f in c}
                e["description"] = _short(e.get("description", ""), 100)
                entries[c["code"]] = e
            if len(rows) >= k:
                continue
            row = [c["code"], c["score"]]
            if c.get("notes"):
                row.append("; ".join(c["notes"]))
            rows.append(row)
        need = {key: v for key, v in n.items() if v is not None}
        choice = n.get("design_choice")
        if choice:
            ranked = [r[0] for r in rows]
            doc = search.lookup(choice, n["kind"])
            if choice in ranked:
                need["design_choice_status"] = f"catalog entry, candidate #{ranked.index(choice) + 1}"
            elif doc:  # the search missed it: still give the agent its citation and description
                entries.setdefault(choice, {**{f: doc[f] for f in ENTRY_FIELDS if f in doc},
                                            "description": _short(doc.get("description", ""), 100)})
                need["design_choice_status"] = "catalog entry, not among the search candidates"
            else:
                need["design_choice_status"] = "not in catalog (new)"
        out_needs.append({**need, "candidates": rows})
    return {"catalog_sha": search.meta["sha"], "catalog_commit_date": search.meta["commit_date"], "k": k,
            "legend": "candidates = [catalog code, score 0..~1.2, note]; details per code in entries. "
                      "Scores rank candidates of one need; they are not probabilities. "
                      "design_choice = what design.json currently uses (may be a new code).",
            "complete_pools": {kind: f"all {len(search.pools[POOL_OF_KIND[kind]])} catalog entries of this kind "
                                     "are in entries, not only the per-need top-k" for kind in complete},
            "needs": out_needs, "entries": dict(sorted(entries.items()))}


def dump_compact(result: dict) -> str:
    """Valid JSON, one line per need and per entry (about half the size of indent=1, still diffable)."""
    one = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    head = ",\n".join(f" {one(k)}:{one(v)}" for k, v in result.items() if k not in ("needs", "entries"))
    needs = ",\n".join(f"  {one(n)}" for n in result["needs"])
    entries = ",\n".join(f"  {one(k)}:{one(v)}" for k, v in result["entries"].items())
    return f"{{\n{head},\n \"needs\":[\n{needs}\n ],\n \"entries\":{{\n{entries}\n }}\n}}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("query")
    q.add_argument("text")
    q.add_argument("--kind", required=True, choices=sorted(POOL_OF_KIND))
    q.add_argument("--data-type")
    for name in ("design", "requirements", "entities"):
        p = sub.add_parser(name)
        p.add_argument("path", type=Path)
        p.add_argument("-o", "--out", type=Path)
    for p in sub.choices.values():
        p.add_argument("-k", type=int, default=10)
    args = ap.parse_args(argv)

    search = CandidateSearch()
    if args.cmd == "query":
        result = search.search(args.text, args.kind, args.k, args.data_type)
    else:
        data = json.loads(args.path.read_text(encoding="utf-8"))
        needs = {"design": needs_from_design, "requirements": needs_from_requirements,
                 "entities": lambda d: d}[args.cmd](data)
        result = run_needs(search, needs, args.k)
    text = dump_compact(result) if args.cmd != "query" else json.dumps(result, ensure_ascii=False, indent=1)
    if getattr(args, "out", None):
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"{len(result['needs'])} needs -> {args.out} (catalog {search.meta['sha'][:8]})")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
