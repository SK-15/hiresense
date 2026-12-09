"""NLI feature: wiring tests that always run, plus model tests that run only if torch + transformers are installed."""
import pytest
from hiresense import features as F, nli, classifier as C


def test_nli_columns_exist_and_default_to_zero():
    p = {"id": "x", "jobs": [{"company": "A", "title": "SE", "start": "2022-01", "end": None, "description": "Built Kafka consumers."}]}
    f = F.extract(p, ["Kafka"], "2026-12")
    assert all(f[k] == 0.0 for k in nli.FEATURES)
    assert len(F.vector(f, F.ALL_FEATURES)) == len(F.FEATURES) + 3


def test_base_classifier_ignores_nli():
    clf = C.MustHaveClassifier(model=None, tau=0.5, features=F.FEATURES, nli=object())
    assert clf.nli is None   # a model trained without NLI features must never call NLI


@pytest.mark.skipif(not nli.available(), reason="torch/transformers not installed")
def test_nli_scores_are_probabilities_and_negation_contradicts():
    m = nli.NLI()
    good = m.score(["Built Kafka consumers processing 2M events a day."], ["Kafka"])
    bad = m.score(["I have never worked with Kafka."], ["Kafka"])
    assert all(0.0 <= v <= 1.0 for v in good.values())
    assert bad["nli_con_max"] > good["nli_con_max"]
    assert m.score([], ["Kafka"]) == {k: 0.0 for k in nli.FEATURES}
