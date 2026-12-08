"""Transparent rule-based must-have assessor. Implements docs/rubric.md.

Used for (1) draft labels that a human reviews, (2) the keyword/rules BASELINE
the trained classifier is compared against.
"""
from __future__ import annotations
import re
from . import ontology as ont
from .sanitize import clean_text, split_sentences

SERVICES = {"tcs", "infosys", "wipro", "cognizant", "capgemini", "hcl", "tech mahindra",
            "accenture", "ltimindtree", "mphasis"}
WEAK = re.compile(r"\b(exposure to|attended|training|assisted|participated|helped test|worked with the .{0,30} team|"
                  r"worked on projects involving|stand-?ups?|reporting)\b", re.I)
STALE_MONTHS = 48
YEARS_MISMATCH = 2.5


def _ym(s):
    if not s:
        return None
    try:
        y, m = s.split("-")
        return int(y) * 12 + int(m) - 1
    except Exception:
        return None


def parse_asof(asof: str) -> int:
    return _ym(asof)


def job_interval(job, asof_m):
    s, e = _ym(job.get("start")), (asof_m if job.get("end") is None else _ym(job.get("end")))
    if s is None or e is None or e < s:
        return None
    return s, e


def has_bad_dates(profile, asof_m) -> bool:
    for j in profile.get("jobs") or []:
        s, e = _ym(j.get("start")), (asof_m if j.get("end") is None else _ym(j.get("end")))
        if s is None or e is None or e < s:
            return True
    return False


def computed_years(profile, asof_m):
    iv = sorted(i for i in (job_interval(j, asof_m) for j in profile.get("jobs") or []) if i)
    if not iv:
        return None
    total, cs, ce = 0, *iv[0]
    for s, e in iv[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            total += ce - cs; cs, ce = s, e
    total += ce - cs
    return round(total / 12, 1)


def _job_text(job):
    clean, flagged = clean_text(job.get("description", ""))
    return clean, flagged


def skill_evidence(profile, skills, asof_m):
    """Best evidence for any of `skills`: returns (strength, quote, source, stale)
    strength in {'strong','weak','list','none'}."""
    best = ("none", None, None, False)
    rank = {"none": 0, "list": 1, "weak": 2, "strong": 3}
    for idx, job in enumerate(profile.get("jobs") or []):
        text, _ = _job_text(job)
        iv = job_interval(job, asof_m)
        stale = iv is not None and (asof_m - iv[1]) > STALE_MONTHS
        for sent in split_sentences(text):
            if any(ont.mentions(sent, s) for s in skills):
                strength = "weak" if WEAK.search(sent) else "strong"
                if iv is None:  # contradictory dates: cannot trust
                    strength = "weak"
                cand = (strength, sent, f"jobs[{idx}].description", stale)
                # prefer strong & non-stale
                if rank[strength] > rank[best[0]] or (strength == best[0] == "strong" and best[3] and not stale):
                    best = cand
    if best[0] == "none":
        for field in ("summary", "title"):
            t, _ = clean_text(profile.get(field) or "")
            if any(ont.mentions(t, s) for s in skills):
                return ("list", t, field, False)
        for sk in profile.get("skills") or []:
            if any(ont.mentions(sk, s) for s in skills):
                return ("list", sk, "skills", False)
    return best


def assess_must(profile, spec, asof_m):
    t = spec["type"]
    if t == "skill_any":
        strength, quote, src, stale = skill_evidence(profile, spec["any"], asof_m)
        if strength == "none":
            return "not_met", None, None
        if strength in ("list", "weak"):
            return "unknown", quote, src
        if stale:
            return "unknown", quote, src
        return "met", quote, src
    if t == "regex":
        rx = re.compile(spec["pattern"], re.I)
        for idx, job in enumerate(profile.get("jobs") or []):
            text, _ = _job_text(job)
            m = rx.search(text)
            if m:
                return "met", m.group(0), f"jobs[{idx}].description"
        return ("not_met" if profile.get("jobs") else "unknown"), None, None
    if t == "years":
        comp = computed_years(profile, asof_m)
        claimed = profile.get("years_experience")
        if comp is None and claimed is None:
            return "unknown", None, None
        if has_bad_dates(profile, asof_m):
            return "unknown", f"claimed={claimed} computed={comp}", "jobs"
        if comp is None:
            yrs, src = claimed, "years_experience"
        else:
            yrs, src = comp, "jobs"
            if claimed is not None and abs(claimed - comp) > YEARS_MISMATCH:
                return "unknown", f"claimed={claimed} computed={comp}", "years_experience"
        ok = spec["min"] <= yrs <= spec["max"]
        return ("met" if ok else "not_met"), f"{yrs} years", src
    if t == "location_any":
        city = (profile.get("city") or "").strip().lower()
        if not city:
            return "unknown", None, None
        return ("met" if any(a in city for a in spec["any"]) else "not_met"), profile.get("city"), "city"
    if t == "not_services_only":
        jobs = profile.get("jobs") or []
        if not jobs:
            return "unknown", None, None
        svc = all((j.get("company") or "").strip().lower() in SERVICES for j in jobs)
        return ("not_met" if svc else "met"), ", ".join(j.get("company", "?") for j in jobs), "jobs"
    raise ValueError(t)


def assess(profile, spec, asof: str):
    asof_m = parse_asof(asof)
    out = []
    for m in spec["must"]:
        v, quote, src = assess_must(profile, m, asof_m)
        out.append({"must": m["id"], "verdict": v, "quote": quote, "source": src})
    return out


def overall(verdicts):
    vs = [v["verdict"] for v in verdicts]
    if all(v == "met" for v in vs):
        return "qualified", 3
    if "not_met" not in vs:
        return "provisional", 2
    return "excluded", (1 if sum(v == "met" for v in vs) / len(vs) >= 0.5 else 0)
