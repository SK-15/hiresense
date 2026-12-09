import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import numpy as np, pytest
from hiresense import classifier as C, features as F
from hiresense.retrieval import Retriever
from hiresense.classifier import load_cases, to_profile

ASOF = (ROOT / "data/asof.txt").read_text().strip()

@pytest.fixture(scope="module")
def setup():
    P = json.loads((ROOT / "data/profiles.json").read_text())
    R = Retriever(P + [to_profile(c) for c in load_cases()], ASOF)
    return R, C.MustHaveClassifier.load()

def test_negation_and_learning_features():
    mk = lambda t: {"id": "x", "jobs": [{"company": "A", "start": "2020-01", "end": None, "description": t}]}
    neg = F.extract(mk("Never written Java professionally."), ["java"], ASOF)
    learn = F.extract(mk("Currently reading about Java."), ["java"], ASOF)
    use = F.extract(mk("Built Java services handling 5M requests/day."), ["java"], ASOF)
    assert neg["n_neg_sents"] == 1 and learn["n_learn_sents"] == 1 and use["n_neg_sents"] == use["n_learn_sents"] == 0

def test_unseen_stress_no_false_met_and_accuracy(setup):
    R, clf = setup
    cs = load_cases("test2"); X, y = C.pairs_from_cases(cs, R, ASOF)
    pred = np.array([C.CLASSES.index(v) for v in clf.decide(clf.predict_proba(X))])
    assert int(((pred == 0) & (y != 0)).sum()) == 0          # never a false "met"
    assert (pred == y).mean() >= 0.85

def test_abstains_to_unknown_when_uncertain():
    clf = C.MustHaveClassifier(None, 0.9)
    assert clf.decide([np.array([0.5, 0.3, 0.2])]) == ["unknown"]
    assert clf.decide([np.array([0.95, 0.03, 0.02])]) == ["met"]

def test_assess_returns_quote_and_probs(setup):
    R, clf = setup
    c = next(c for c in load_cases("dev") if c["truth"] == "met")
    out = clf.assess(to_profile(c), {"id": "s", "any": [c["skill"]]}, ASOF, R)
    assert out["verdict"] == "met" and out["quote"] and abs(sum(out["probs"].values()) - 1) < 0.01

def test_stale_use_not_met(setup):
    R, clf = setup
    c = next(c for c in load_cases("dev") if c["ended"])
    out = clf.assess(to_profile(c), {"id": "s", "any": [c["skill"]]}, ASOF, R)
    assert out["verdict"] == "unknown"
