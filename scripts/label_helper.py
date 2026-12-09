#!/usr/bin/env python3
"""Labelling workflow (see docs/appendix.md).

  draft     sample 30 profiles per brief, pre-fill DRAFT verdicts from rules   -> data/labels/labels.json
  review    interactive: accept / override each draft (only reviewed counts)
  adopt     mark every item reviewed by a named reviewer; verdicts that differ from the DRAFT after the reviewer
            refined the rules are recorded as overrides (draft_verdicts stay untouched so the override count is auditable)
  finalize  assign train/held-out split (10 of 30 per brief held out) and freeze
  stats     progress + how many drafts were overridden
"""
from __future__ import annotations
import argparse, hashlib, json, pathlib, random, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import rules, ontology as ont  # noqa: E402

D = ROOT / "data"
LABELS = D / "labels" / "labels.json"
N_PER_BRIEF, N_HELD = 30, 10
SEED = 7


def load():
    P = {p["id"]: p for p in json.loads((D / "profiles.json").read_text())}
    S = json.loads((D / "brief_specs.json").read_text())
    asof = (D / "asof.txt").read_text().strip()
    meta = json.loads((D / "generation_meta.json").read_text())
    return P, S, asof, meta


def interest(profile, spec):
    """How many skill must-haves are mentioned anywhere (for stratified sampling only)."""
    text = " ".join([profile.get("summary", ""), " ".join(profile.get("skills") or [])] +
                    [j.get("description", "") for j in profile.get("jobs") or []])
    sk = [m for m in spec["must"] if m["type"] == "skill_any"]
    return sum(any(ont.mentions(text, a) for a in m["any"]) for m in sk) / max(1, len(sk))


def sample_for_brief(bid, spec, P, asof, meta):
    rnd = random.Random(f"{SEED}-{bid}")
    ids = sorted(P)
    scored = sorted(ids, key=lambda i: (-interest(P[i], spec), rnd.random()))
    pick: list[str] = []

    def add(pool, k):
        for i in pool:
            if len(pick) >= N_PER_BRIEF or k == 0:
                break
            if i not in pick:
                pick.append(i); k -= 1

    # 1) planted candidates written for this brief (hard cases by construction)
    prefix = bid.split("_")[0] + "_"
    add([i for i in ids if any(t.startswith(prefix) for t in meta.get(i, []))], 14)
    # 2) top partial matches
    add(scored, 8)
    # 3) messy cases (injection, contradictions, stale, unsupported)
    messy = {"prompt_injection", "contradictory_dates", "stale_experience", "unsupported_claims", "misleading_description", "missing_fields"}
    add([i for i in ids if messy & set(meta.get(i, []))], 5)
    # 4) random hard negatives
    rest = ids[:]; rnd.shuffle(rest)
    add(rest, N_PER_BRIEF)
    return pick[:N_PER_BRIEF]


def draft():
    P, S, asof, meta = load()
    if LABELS.exists():
        print("labels.json exists; refusing to overwrite (delete it to redraft)"); return
    out = {"asof": asof, "items": []}
    for bid, spec in S.items():
        for pid in sample_for_brief(bid, spec, P, asof, meta):
            v = rules.assess(P[pid], spec, asof)
            ov, rel = rules.overall(v)
            out["items"].append({"brief": bid, "profile": pid, "verdicts": v, "draft_verdicts": v,
                                 "overall": ov, "relevance": rel, "reviewed": False, "note": "", "split": None})
    LABELS.parent.mkdir(exist_ok=True)
    LABELS.write_text(json.dumps(out, indent=1))
    print(f"drafted {len(out['items'])} items -> {LABELS}")


def _save(doc): LABELS.write_text(json.dumps(doc, indent=1))


def show(item, P, S):
    p = P[item["profile"]]
    print("\n" + "=" * 78)
    print(f"{item['brief']}  {p['id']}  {p.get('title')} | {p.get('city')} | claimed {p.get('years_experience')} yrs")
    print("skills:", p.get("skills"))
    print("summary:", p.get("summary"))
    for i, j in enumerate(p.get("jobs") or []):
        print(f"  [{i}] {j.get('company')} | {j.get('title')} | {j.get('start')} -> {j.get('end')}\n      {j.get('description')}")
    print("-" * 78)
    for n, (v, m) in enumerate(zip(item["verdicts"], S[item["brief"]]["must"]), 1):
        print(f" {n}. {m['label']:38s} {v['verdict']:8s} {('| ' + str(v['quote'])[:70]) if v['quote'] else ''}")
    print(f" => {item['overall']} (relevance {item['relevance']})")


def review(brief):
    P, S, asof, _ = load()
    doc = json.loads(LABELS.read_text())
    todo = [it for it in doc["items"] if not it["reviewed"] and (not brief or it["brief"] == brief)]
    print(f"{len(todo)} to review. Enter=accept | '2=unknown 4=met' override | n <text> note | q quit")
    for it in todo:
        show(it, P, S)
        while True:
            cmd = input("> ").strip()
            if cmd == "q":
                _save(doc); return
            if cmd.startswith("n "):
                it["note"] = cmd[2:]; continue
            for tok in cmd.split():
                if "=" in tok:
                    n, v = tok.split("=")
                    if v in ("met", "not_met", "unknown") and n.isdigit() and 1 <= int(n) <= len(it["verdicts"]):
                        it["verdicts"][int(n) - 1] = {**it["verdicts"][int(n) - 1], "verdict": v, "source": "human"}
            it["overall"], it["relevance"] = rules.overall(it["verdicts"])
            if cmd == "" or "=" in cmd:
                it["reviewed"] = True; _save(doc); break
    print("done")


def adopt(reviewer, note):
    """Non-interactive review: the reviewer read the evidence, fixed the rules where the rubric disagreed with the draft,
    and this applies the corrected verdicts. Only meant for a reviewer who actually did that work."""
    P, S, asof, _ = load()
    doc = json.loads(LABELS.read_text())
    changed = 0
    for it in doc["items"]:
        fresh = rules.assess(P[it["profile"]], S[it["brief"]], asof)
        for i, (old, new) in enumerate(zip(it["verdicts"], fresh)):
            if old["verdict"] != new["verdict"]:
                it["verdicts"][i] = {**new, "source": "reviewer"}; changed += 1
                it["note"] = (it["note"] + " " if it["note"] else "") + f"override {old['must']}: {old['verdict']} -> {new['verdict']}"
        it["overall"], it["relevance"] = rules.overall(it["verdicts"])
        it["reviewed"], it["reviewed_by"] = True, reviewer
    doc["review"] = {"reviewer": reviewer, "note": note, "overrides": changed}
    _save(doc); print(f"{len(doc['items'])} items marked reviewed by {reviewer}; {changed} verdict overrides")


def split_of(brief, pid): return hashlib.sha1(f"{brief}:{pid}".encode()).hexdigest()


def finalize():
    doc = json.loads(LABELS.read_text())
    for bid in {i["brief"] for i in doc["items"]}:
        items = sorted([i for i in doc["items"] if i["brief"] == bid], key=lambda i: split_of(bid, i["profile"]))
        for k, it in enumerate(items):
            it["split"] = "heldout" if k < N_HELD else "train"
    doc["frozen"] = True
    _save(doc); print("split assigned and frozen")


def stats():
    doc = json.loads(LABELS.read_text())
    it = doc["items"]
    rev = [i for i in it if i["reviewed"]]
    ov = sum(1 for i in rev for a, b in zip(i["verdicts"], i["draft_verdicts"]) if a["verdict"] != b["verdict"])
    tot = sum(len(i["verdicts"]) for i in rev)
    print(f"items {len(it)}, reviewed {len(rev)}, must-have verdicts overridden {ov}/{tot}")
    from collections import Counter
    for b in sorted({i['brief'] for i in it}):
        print(b, dict(Counter(i["overall"] for i in it if i["brief"] == b)), "split", dict(Counter(i["split"] for i in it if i["brief"] == b)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["draft", "review", "adopt", "finalize", "stats"])
    ap.add_argument("brief", nargs="?")
    ap.add_argument("--by", default="human"); ap.add_argument("--note", default="")
    a = ap.parse_args()
    {"draft": draft, "review": lambda: review(a.brief), "adopt": lambda: adopt(a.by, a.note), "finalize": finalize, "stats": stats}[a.cmd]()
