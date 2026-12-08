"""Independent, hand-written stress cases (data/stress_cases.json). Truth is the author's judgement,
NOT produced by the rule assessor. dev = used for training augmentation; test = never touched."""
import json, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[2]


def load_cases(split=None):
    cs = json.loads((ROOT / "data/stress_cases.json").read_text())
    return [c for c in cs if split is None or c["split"] == split]


def to_profile(c):
    ended = c["ended"]
    start = "2014-01" if ended else "2020-01"
    return {"id": c["id"], "city": "Bengaluru", "years_experience": 6, "title": "Software Engineer", "summary": "Software engineer.",
            "skills": [], "jobs": [{"company": "Acme Labs", "title": "Software Engineer", "start": start, "end": ended or None,
                                    "description": c["text"]}]}
