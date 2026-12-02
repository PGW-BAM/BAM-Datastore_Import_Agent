"""Recall of the stage-1 candidate search against the frozen FB72 reference.

For every need in evals/model_compare/entities.json whose reference lists accepted catalog codes,
find the rank of the first accepted code in the candidate list. A need is only solvable by the
gap-analyzer if the right entry is in its list, so recall@10 is the number that matters.

Usage:  python evals/candidates/eval_recall.py [-k 10] [--lang en|de] [--verbose]
  --lang de  uses the German query variants in queries_de.json (same ids, same reference)
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from catalog_candidates import CandidateSearch  # noqa: E402

REF_DIR = ROOT / "evals" / "model_compare"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", type=int, default=10)
    ap.add_argument("--lang", choices=["en", "de", "both"], default="en",
                    help="both = 'EN // DE', the form requirements.json labels have in the pipeline")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    entities = json.loads((REF_DIR / "entities.json").read_text(encoding="utf-8"))
    reference = json.loads((REF_DIR / "reference.json").read_text(encoding="utf-8"))
    if args.lang != "en":
        de = json.loads((HERE / "queries_de.json").read_text(encoding="utf-8"))
        join = (lambda e: de[e["id"]]) if args.lang == "de" else (lambda e: f"{e['need']} // {de[e['id']]}")
        entities = [{**e, "need": join(e)} for e in entities if e["id"] in de]

    t0 = time.perf_counter()
    search = CandidateSearch()
    t_build = time.perf_counter() - t0

    ranks, misses, by_kind = {}, [], {}
    t0 = time.perf_counter()
    for e in entities:
        accepted = reference.get(e["id"], {}).get("codes") or []
        if not accepted:
            continue  # CREATE without a peer: nothing to retrieve
        cands = search.search(e["need"], e["kind"], k=args.k)
        codes = [c["code"] for c in cands]
        rank = next((i + 1 for i, c in enumerate(codes) if c in accepted), None)
        ranks[e["id"]] = rank
        by_kind.setdefault(e["kind"], []).append(rank)
        if rank is None or rank > 3 or args.verbose:
            misses.append((e, accepted, rank, codes[:5]))
    t_query = time.perf_counter() - t0

    def recall(rs, k):
        return sum(1 for r in rs if r and r <= k) / len(rs)

    rs = list(ranks.values())
    print(f"catalog {search.meta['sha'][:8]}  lang={args.lang}  needs scored: {len(rs)}"
          f"  (index {t_build:.2f}s, queries {t_query:.2f}s)")
    def in_list(rs):  # small pools are delivered completely, so "in the list" can exceed @k
        return sum(1 for r in rs if r) / len(rs)

    print(f"recall@1 {recall(rs, 1):.0%}  @3 {recall(rs, 3):.0%}  @5 {recall(rs, 5):.0%}"
          f"  @{args.k} {recall(rs, args.k):.0%}  in list {in_list(rs):.0%}"
          f"  MRR {sum(1 / r for r in rs if r) / len(rs):.2f}")
    print()
    print(f"{'kind':16} {'n':>3} {'@1':>5} {'@3':>5} {'@' + str(args.k):>5} {'list':>5}")
    for kind, krs in sorted(by_kind.items()):
        print(f"{kind:16} {len(krs):3} {recall(krs, 1):5.0%} {recall(krs, 3):5.0%} {recall(krs, args.k):5.0%}"
              f" {in_list(krs):5.0%}")
    if misses:
        print("\nrank > 3 or missing:" if not args.verbose else "\nall:")
        for e, acc, rank, top in misses:
            print(f"  {e['id']} rank={rank}  want {acc[:2]}  got {top}")
            print(f"      need: {e['need'][:110]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
