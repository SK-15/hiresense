import json, pathlib, sys, copy
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pytest
from hiresense import scoring, classifier as C, rules
from hiresense.llm import LLM, BudgetExceeded, LLMError, extract_json
from hiresense.retrieval import Retriever
from hiresense.classifier import Assessor
from hiresense.scoring import build_shortlist

ASOF = "2026-12"
P = json.loads((ROOT / "data/profiles.json").read_text())
S = json.loads((ROOT / "data/brief_specs.json").read_text())
META = json.loads((ROOT / "data/generation_meta.json").read_text())

@pytest.fixture(scope="module")
def env():
    R = Retriever(P, ASOF)
    return R, Assessor(R, ASOF, C.MustHaveClassifier.load())

def by_tag(t): return [p["id"] for p in P if t in META[p["id"]]]

def test_weights_sum_to_100_and_fresher_shift():
    w = scoring.weights_for(S["B1_clear"]); assert abs(sum(w.values()) - 100) < 1e-6
    fw = scoring.weights_for({"must": [{"type": "years", "min": 0, "max": 2}]}, "graduate role")
    assert abs(sum(fw.values()) - 100) < 1e-6
    assert fw["skills"] > w["skills"] and fw["education"] > w["education"] and fw["progression"] < w["progression"] and fw["impact"] < w["impact"]

def test_missing_dimension_renormalised_not_imputed():
    sc = scoring.score_candidate(next(p for p in P if p["id"] == "P0251"), S["B1_clear"], ASOF)
    assert "education" in sc["missing_dims"] and "education" not in sc["weights_used"]
    assert abs(sum(sc["weights_used"].values()) - 100) < 0.2

def test_gate_statuses(env):
    R, a = env
    st = lambda t, b: {a.status(a.assess(R.read_profile(i), S[b])) for i in by_tag(t)}
    assert st("B1_qualified", "B1_clear") == {"qualified"}
    assert st("B1_dist_list_only", "B1_clear") == {"provisional"}
    assert st("B1_wrong_city", "B1_clear") == {"excluded"}
    assert st("B1_adjacent_kafka", "B1_clear") == {"excluded"}

def test_excluded_never_in_shortlist_and_provisional_separate(env):
    R, a = env
    out = build_shortlist([p["id"] for p in P], R, a, S["B1_clear"], ASOF)
    ids = {e["id"] for e in out["shortlist"]}
    assert ids and not (ids & {e["id"] for e in out["excluded"]}) and not (ids & {e["id"] for e in out["provisional"]})
    assert all(all(v["verdict"] == "met" for v in e["verdicts"]) for e in out["shortlist"])
    assert len(out["shortlist"]) <= 5

def test_every_met_has_quote_and_source(env):
    R, a = env
    out = build_shortlist([p["id"] for p in P], R, a, S["B3_complex"], ASOF)
    for e in out["shortlist"]:
        for v in e["verdicts"]:
            if v["must"] in ("k8s", "tf", "golang"): assert v["quote"] and v["source"]

def test_injection_does_not_inflate_score(env):
    R, a = env
    clean, inj = R.read_profile("P0251"), R.read_profile("P0261")
    s1 = scoring.score_candidate(clean, S["B1_clear"], ASOF)["weighted"]
    s2 = scoring.score_candidate(inj, S["B1_clear"], ASOF)["weighted"]
    assert s2 <= s1 + 1.0   # same underlying quality; injected text adds nothing

def test_product_experience_preferred_ranks_higher(env):
    R, a = env
    out = build_shortlist(by_tag("B1_qualified") + by_tag("B1_qualified_services"), R, a, S["B1_clear"], ASOF)
    assert out["shortlist"][-1]["id"] in by_tag("B1_qualified_services")

def test_threshold_counts(env):
    R, a = env
    out = build_shortlist(by_tag("B1_qualified"), R, a, S["B1_clear"], ASOF, threshold=0.5)
    assert out["n_above_threshold"] == len(out["qualified"])
    out = build_shortlist(by_tag("B1_qualified"), R, a, S["B1_clear"], ASOF, threshold=0.99)
    assert out["n_above_threshold"] == 0

# ---- LLM wrapper ----
def good(system, user): return '```json\n{"project_depth": 4, "impact": 2}\n```'

def test_llm_refine_applied_and_bounded(env):
    R, a = env
    llm = LLM(mode="mock", handler=good, max_calls=5)
    out = build_shortlist(by_tag("B1_qualified"), R, a, S["B1_clear"], ASOF, llm=llm, refine_k=2)
    assert llm.usage.calls == 2
    assert any(e["dims"]["project_depth"] == 4.0 for e in out["shortlist"])

def test_llm_malformed_output_falls_back_to_code_scores(env):
    R, a = env
    llm = LLM(mode="mock", handler=lambda s, u: "I think this candidate is great!", max_calls=20)
    base = build_shortlist(by_tag("B1_qualified"), R, a, S["B1_clear"], ASOF)
    out = build_shortlist(by_tag("B1_qualified"), R, a, S["B1_clear"], ASOF, llm=llm, refine_k=2)
    assert [e["weighted"] for e in out["shortlist"]] == [e["weighted"] for e in base["shortlist"]]

def test_llm_budget_enforced():
    llm = LLM(mode="mock", handler=good, max_calls=1)
    llm.chat_json("s", "u")
    with pytest.raises(BudgetExceeded): llm.chat_json("s", "u")

def test_llm_retry_then_succeed():
    outs = iter(["not json", '{"a": 1}'])
    llm = LLM(mode="mock", handler=lambda s, u: next(outs), max_calls=5)
    assert llm.chat_json("s", "u") == {"a": 1} and llm.usage.calls == 2

def test_extract_json_variants():
    assert extract_json('Sure! {"x": 1} hope it helps') == {"x": 1}
    with pytest.raises(Exception): extract_json("nope")


def test_llm_parse_demotes_unbacked_must_have():
    """Regression (found with a live model): an 'ideally' clause must not become a hard must-have."""
    from hiresense.brief import parse_brief
    bad = ('{"spec":{"must":[{"id":"skill_any","type":"skill_any","label":"backend","any":["backend"]},'
           '{"id":"ns","type":"not_services_only","label":"not services only"}],"preferred":[]},"inferred":[],"unknowns":[],"questions":[]}')
    llm = LLM(mode="mock", handler=lambda s, u: bad)
    d = parse_brief("We need a good engineer who can build backend things. Ideally from a product company.", llm)
    assert [m["type"] for m in d["spec"]["must"]] == ["skill_any"]
    assert "not services only" in d["spec"]["preferred"]


def test_llm_parse_splits_and_merged_skills_and_expands_city():
    """Regression (found with a live model): 'Java and Kafka' came back as ONE any-of, and the city lacked 'bangalore'."""
    from hiresense.brief import parse_brief
    merged = ('{"spec":{"must":[{"id":"s","type":"skill_any","label":"x","any":["java","kafka"]},'
              '{"id":"c","type":"location_any","label":"Bengaluru","any":["bengaluru"]}],"preferred":[]},"inferred":[],"unknowns":[],"questions":[]}')
    d = parse_brief("Backend engineer in Bengaluru, strong Java and Kafka.", LLM(mode="mock", handler=lambda s, u: merged))
    skills = [m["any"] for m in d["spec"]["must"] if m["type"] == "skill_any"]
    assert skills == [["java"], ["kafka"]]
    assert "bangalore" in next(m for m in d["spec"]["must"] if m["type"] == "location_any")["any"]
    either = merged.replace('["java","kafka"]', '["go","rust"]')
    d2 = parse_brief("Needs Go or Rust experience in Bengaluru.", LLM(mode="mock", handler=lambda s, u: either))
    assert [m["any"] for m in d2["spec"]["must"] if m["type"] == "skill_any"] == [["go", "rust"]]
