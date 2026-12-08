import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from hiresense.ontology import find_skills, mentions, adjacent, canonical

D = pathlib.Path(__file__).resolve().parents[1] / "data"

def test_alias_resolution():
    assert canonical("K8s") == "kubernetes"
    assert canonical("postgres") == "postgresql"

def test_go_not_english_word():
    assert "go" not in find_skills("We go to market and go live")
    assert "go" in find_skills("Built services in Go and Rust")

def test_adjacent_not_equal_to_mention():
    assert "pulsar" in adjacent("kafka")
    assert not mentions("Built Pulsar pipelines", "kafka")

def test_profiles_shape():
    P = json.loads((D / "profiles.json").read_text())
    assert 200 <= len(P) <= 300
    assert all("id" in p for p in P) and len({p["id"] for p in P}) == len(P)

def test_briefs_five_kinds():
    B = json.loads((D / "briefs.json").read_text())
    assert [b["kind"] for b in B] == ["clear", "vague", "complex", "hard_to_fill", "transferable"]

def test_messy_cases_present():
    meta = json.loads((D / "generation_meta.json").read_text())
    tags = {t for v in meta.values() for t in v}
    for need in ["missing_fields", "contradictory_dates", "inconsistent_terms", "unsupported_claims",
                 "ambiguous_title", "stale_experience", "misleading_description", "prompt_injection"]:
        assert need in tags
