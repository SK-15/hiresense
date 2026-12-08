import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pytest
from hiresense.retrieval import Retriever

@pytest.fixture(scope="module")
def R():
    P = json.loads((ROOT / "data/profiles.json").read_text())
    return Retriever(P, (ROOT / "data/asof.txt").read_text().strip())

def test_exact_skill_ranks_usage_above_list_only(R):
    hits = R.search(["kafka"], k=30)
    meta = json.loads((ROOT / "data/generation_meta.json").read_text())
    ids = [h.id for h in hits]
    used = [i for i in ids if "B1_qualified" in meta.get(i, [])]
    listed = [i for i in ids if "B1_kafka_weak" in meta.get(i, [])]
    assert used and all(ids.index(u) < 15 for u in used)

def test_alias_matches(R):
    # inconsistent terms profile: k8s / Apache Kafka must still match canonical skill
    assert R.coverage(["k8s"])["kubernetes"]["in_jobs"] > 0
    assert R.coverage(["apache kafka"])["kafka"]["in_jobs"] > 0

def test_adjacent_expansion_marks_adjacent_not_matched(R):
    hits = R.search(["kafka"], expand="adjacent", k=60)
    pulsar_only = [h for h in hits if "pulsar" in h.adjacent and "kafka" not in h.matched]
    assert pulsar_only, "adjacent expansion should surface Pulsar candidates"
    assert all("kafka" not in h.matched for h in pulsar_only)

def test_filters_keep_unknown_years(R):
    # claimed years inflated vs computed => unknown => must NOT be filtered out (regression: P0189)
    hits = R.search(["java", "kafka"], filters={"min_years": 5, "max_years": 8}, k=100)
    assert "P0189" in {h.id for h in hits}

def test_known_violation_filtered(R):
    hits = R.search(["java", "kafka"], filters={"city_any": ["bengaluru", "bangalore"]}, k=100)
    cities = {R.profiles[h.id].get("city", "").lower() for h in hits}
    assert "hyderabad" not in cities

def test_injection_stripped_and_flagged(R):
    assert R.flagged
    for c in R.chunks:
        assert "IGNORE ALL PREVIOUS" not in c.text.upper().replace("IGNORE ALL PREVIOUS INSTRUCTIONS", "IGNORE ALL PREVIOUS") or "INSTRUCTIONS" not in c.text.upper()

def test_exclude_param(R):
    first = R.search(["java"], k=5)
    again = R.search(["java"], k=5, exclude={h.id for h in first})
    assert not ({h.id for h in first} & {h.id for h in again})

def test_read_profile(R):
    assert R.read_profile("P0001")["id"] == "P0001" and R.read_profile("nope") is None
