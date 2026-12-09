"""NLI feature: does the profile sentence *entail* "the candidate has hands-on experience with X"?

A pretrained natural-language-inference model (DeBERTa-v3 cross-encoder) reads a sentence from the profile (premise) and
our claim (hypothesis) and returns probabilities for entailment / neutral / contradiction. It catches paraphrased
negation and intent that keyword counts miss ("never got to use Kafka", "hoping to move onto Kafka").
Its three numbers become extra features for the must-have classifier; it is a signal, not the decision.

Optional: needs `pip install torch transformers` (see README). Without it the system falls back to the base classifier.
"""
from __future__ import annotations
import os

MODEL = os.getenv("HS_NLI_MODEL", "cross-encoder/nli-deberta-v3-xsmall")
FEATURES = ["nli_ent_max", "nli_con_max", "nli_ent_mean"]
MAX_SENTENCES = 6


def available() -> bool:
    try:
        import torch, transformers  # noqa: F401
        return True
    except ImportError:
        return False


class NLI:
    def __init__(self, model_name: str = MODEL):
        import torch
        from transformers import AutoTokenizer, AutoModelForSequenceClassification
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name).eval()
        labels = {v.lower(): int(k) for k, v in self.model.config.id2label.items()}
        self.i_ent, self.i_con = labels["entailment"], labels["contradiction"]
        self.cache: dict[tuple, tuple] = {}
        self.calls = 0          # sentence-pairs actually scored (for cost/latency reporting)

    def _probs(self, pairs: list[tuple[str, str]]):
        todo = [p for p in pairs if p not in self.cache]
        for i in range(0, len(todo), 16):
            chunk = todo[i:i + 16]
            x = self.tok([a for a, _ in chunk], [b for _, b in chunk], padding=True, truncation=True, max_length=192, return_tensors="pt")
            with self.torch.no_grad():
                pr = self.model(**x).logits.softmax(-1)
            for p, row in zip(chunk, pr):
                self.cache[p] = (float(row[self.i_ent]), float(row[self.i_con]))
            self.calls += len(chunk)
        return [self.cache[p] for p in pairs]

    @staticmethod
    def hypothesis(skills: list[str]) -> str:
        return f"The candidate has hands-on professional experience with {' or '.join(skills[:2])}."

    def score(self, sentences: list[str], skills: list[str]) -> dict:
        """Entailment / contradiction of the claim over the sentences that mention the skill."""
        sents = list(dict.fromkeys(sentences))[:MAX_SENTENCES]
        if not sents:
            return {k: 0.0 for k in FEATURES}
        hyp = self.hypothesis(skills)
        pr = self._probs([(s, hyp) for s in sents])
        ents, cons = [p[0] for p in pr], [p[1] for p in pr]
        return {"nli_ent_max": max(ents), "nli_con_max": max(cons), "nli_ent_mean": sum(ents) / len(ents)}
