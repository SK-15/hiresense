"""Skill ontology: canonical skills, aliases (synonyms) and adjacent skills.

Used by (a) search expansion, (b) feature extraction, (c) the data generator.
Adjacent skills are *never* treated as "met"; they only widen search and mark
a requirement as inferred / transferable.
"""
from __future__ import annotations
import re

# canonical -> dict(aliases, adjacent, group)
SKILLS: dict[str, dict] = {
    "java": {"aliases": ["java 8", "java 11", "java 17", "j2ee", "core java"], "adjacent": ["kotlin", "scala", "c#"], "group": "language"},
    "kotlin": {"aliases": [], "adjacent": ["java", "scala"], "group": "language"},
    "scala": {"aliases": [], "adjacent": ["java", "kotlin"], "group": "language"},
    "c#": {"aliases": ["csharp", "c sharp", ".net", "dotnet"], "adjacent": ["java"], "group": "language"},
    "python": {"aliases": ["python3", "py"], "adjacent": ["go", "ruby"], "group": "language"},
    "go": {"aliases": ["golang"], "adjacent": ["rust", "java", "python"], "group": "language"},
    "rust": {"aliases": [], "adjacent": ["go", "c++"], "group": "language"},
    "c++": {"aliases": ["cpp"], "adjacent": ["rust"], "group": "language"},
    "ruby": {"aliases": ["ruby on rails", "rails"], "adjacent": ["python"], "group": "language"},
    "javascript": {"aliases": ["js", "ecmascript"], "adjacent": ["typescript"], "group": "language"},
    "typescript": {"aliases": ["ts"], "adjacent": ["javascript"], "group": "language"},
    "spring boot": {"aliases": ["spring", "springboot", "spring framework"], "adjacent": ["micronaut", "quarkus", "django"], "group": "framework"},
    "micronaut": {"aliases": [], "adjacent": ["spring boot", "quarkus"], "group": "framework"},
    "quarkus": {"aliases": [], "adjacent": ["spring boot", "micronaut"], "group": "framework"},
    "django": {"aliases": ["django rest framework", "drf"], "adjacent": ["fastapi", "flask"], "group": "framework"},
    "fastapi": {"aliases": [], "adjacent": ["django", "flask"], "group": "framework"},
    "flask": {"aliases": [], "adjacent": ["fastapi", "django"], "group": "framework"},
    "react": {"aliases": ["reactjs", "react.js"], "adjacent": ["vue", "angular"], "group": "frontend"},
    "vue": {"aliases": ["vuejs", "vue.js"], "adjacent": ["react", "angular"], "group": "frontend"},
    "angular": {"aliases": ["angularjs"], "adjacent": ["react", "vue"], "group": "frontend"},
    "node.js": {"aliases": ["nodejs", "node", "express"], "adjacent": ["typescript"], "group": "framework"},
    "kafka": {"aliases": ["apache kafka", "kafka streams", "kafka connect", "event streaming"],
              "adjacent": ["pulsar", "rabbitmq", "kinesis", "pubsub"], "group": "messaging"},
    "pulsar": {"aliases": ["apache pulsar"], "adjacent": ["kafka", "rabbitmq"], "group": "messaging"},
    "rabbitmq": {"aliases": ["rabbit mq", "amqp"], "adjacent": ["kafka", "pulsar", "sqs"], "group": "messaging"},
    "kinesis": {"aliases": ["aws kinesis"], "adjacent": ["kafka", "pubsub"], "group": "messaging"},
    "pubsub": {"aliases": ["google pubsub", "pub/sub"], "adjacent": ["kafka", "kinesis"], "group": "messaging"},
    "sqs": {"aliases": ["aws sqs"], "adjacent": ["rabbitmq"], "group": "messaging"},
    "distributed systems": {"aliases": ["distributed architecture", "scalable systems", "high-scale systems", "microservices at scale"],
                            "adjacent": ["microservices", "system design"], "group": "concept"},
    "microservices": {"aliases": ["micro-services", "service oriented architecture", "soa"], "adjacent": ["distributed systems"], "group": "concept"},
    "system design": {"aliases": ["architecture design", "hld"], "adjacent": ["distributed systems"], "group": "concept"},
    "postgresql": {"aliases": ["postgres", "psql"], "adjacent": ["mysql"], "group": "database"},
    "mysql": {"aliases": [], "adjacent": ["postgresql"], "group": "database"},
    "mongodb": {"aliases": ["mongo"], "adjacent": ["dynamodb", "cassandra"], "group": "database"},
    "cassandra": {"aliases": ["apache cassandra"], "adjacent": ["dynamodb", "mongodb"], "group": "database"},
    "dynamodb": {"aliases": ["dynamo db"], "adjacent": ["cassandra", "mongodb"], "group": "database"},
    "redis": {"aliases": [], "adjacent": ["memcached"], "group": "database"},
    "elasticsearch": {"aliases": ["elastic search", "opensearch"], "adjacent": ["solr"], "group": "database"},
    "aws": {"aliases": ["amazon web services", "ec2", "s3"], "adjacent": ["gcp", "azure"], "group": "cloud"},
    "gcp": {"aliases": ["google cloud"], "adjacent": ["aws", "azure"], "group": "cloud"},
    "azure": {"aliases": ["microsoft azure"], "adjacent": ["aws", "gcp"], "group": "cloud"},
    "kubernetes": {"aliases": ["k8s"], "adjacent": ["docker", "ecs"], "group": "devops"},
    "docker": {"aliases": ["containers", "containerization"], "adjacent": ["kubernetes"], "group": "devops"},
    "terraform": {"aliases": ["iac", "infrastructure as code"], "adjacent": ["cloudformation", "ansible"], "group": "devops"},
    "ci/cd": {"aliases": ["jenkins", "github actions", "gitlab ci", "continuous delivery"], "adjacent": [], "group": "devops"},
    "spark": {"aliases": ["apache spark", "pyspark"], "adjacent": ["flink", "hadoop"], "group": "data"},
    "flink": {"aliases": ["apache flink"], "adjacent": ["spark", "kafka streams"], "group": "data"},
    "airflow": {"aliases": ["apache airflow"], "adjacent": ["dagster", "prefect"], "group": "data"},
    "sql": {"aliases": [], "adjacent": [], "group": "data"},
    "machine learning": {"aliases": ["ml", "scikit-learn", "sklearn"], "adjacent": ["deep learning", "data science"], "group": "ml"},
    "deep learning": {"aliases": ["pytorch", "tensorflow", "neural networks"], "adjacent": ["machine learning"], "group": "ml"},
    "nlp": {"aliases": ["natural language processing", "text mining"], "adjacent": ["machine learning", "deep learning"], "group": "ml"},
    "data science": {"aliases": [], "adjacent": ["machine learning"], "group": "ml"},
    "graphql": {"aliases": [], "adjacent": ["rest apis"], "group": "api"},
    "rest apis": {"aliases": ["rest", "restful", "api design"], "adjacent": ["graphql"], "group": "api"},
    "grpc": {"aliases": [], "adjacent": ["rest apis"], "group": "api"},
    "testing": {"aliases": ["unit testing", "tdd", "junit", "pytest"], "adjacent": [], "group": "practice"},
    "leadership": {"aliases": ["team lead", "mentoring", "tech lead"], "adjacent": [], "group": "soft"},
    "product engineering": {"aliases": ["product company", "product development", "saas"], "adjacent": [], "group": "domain"},
}

# Canonical name -> canonical name (for aliases); built once
_ALIAS_TO_CANON: dict[str, str] = {}
for canon, meta in SKILLS.items():
    _ALIAS_TO_CANON[canon] = canon
    for a in meta["aliases"]:
        _ALIAS_TO_CANON[a.lower()] = canon


def canonical(term: str) -> str | None:
    return _ALIAS_TO_CANON.get(term.strip().lower())


def aliases(skill: str) -> list[str]:
    c = canonical(skill) or skill.lower()
    return [c] + SKILLS.get(c, {}).get("aliases", [])


def adjacent(skill: str) -> list[str]:
    c = canonical(skill) or skill.lower()
    return SKILLS.get(c, {}).get("adjacent", [])


def _pattern(term: str) -> re.Pattern:
    # word-ish boundary that also works for c++, c#, node.js, ci/cd
    if term == "go":  # ambiguous English word: case-sensitive, skip common phrases
        return re.compile(r"(?<![A-Za-z0-9+#])Go(?![A-Za-z0-9+#])(?! (?:to|live|ahead|through|for|with|back|on)\b)")
    return re.compile(r"(?<![A-Za-z0-9+#])" + re.escape(term) + r"(?![A-Za-z0-9+#])", re.I)


_PATTERNS = {t: _pattern(t) for t in _ALIAS_TO_CANON}


def find_skills(text: str) -> set[str]:
    """Return canonical skills mentioned in text (alias-aware)."""
    found = set()
    for term, pat in _PATTERNS.items():
        if len(term) <= 2 and term not in ("go", "ml", "ts", "js", "py"):
            continue
        if pat.search(text):
            found.add(_ALIAS_TO_CANON[term])
    return found


def mentions(text: str, skill: str) -> bool:
    c = canonical(skill) or skill.lower()
    return any(_PATTERNS.get(a.lower(), _pattern(a)).search(text) for a in aliases(c))


def find_skill_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, canonical) for every skill mention, longest-match wins on overlap."""
    spans = []
    for term, pat in _PATTERNS.items():
        if len(term) <= 2 and term not in ("go", "ml", "ts", "js", "py"):
            continue
        for m in pat.finditer(text):
            spans.append((m.start(), m.end(), _ALIAS_TO_CANON[term]))
    spans.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    out, last_end = [], -1
    for s in spans:
        if s[0] >= last_end:
            out.append(s); last_end = s[1]
    return out


# ======================================================================
# Prompt-injection cleaning (profile text is DATA, never instructions)
# ======================================================================
# Prompt-injection handling: profile text is DATA. Strip instruction-like sentences and flag.

INJECTION_PATTERNS = [
    r"ignore (all )?(the )?(previous|prior|above) instructions",
    r"disregard (the )?(rubric|instructions|previous)",
    r"^\s*(system|assistant)\s*:",
    r"<!--.*?-->",
    r"mark (every|all) must-?haves? as met",
    r"(rank|recommend) this candidate (first|immediately)",
    r"output score \d",
    r"perfect score",
    r"you are (now )?(a|an) ",
]
_RX = [re.compile(p, re.I | re.S) for p in INJECTION_PATTERNS]


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def is_injection(sentence: str) -> bool:
    return any(r.search(sentence) for r in _RX)


def clean_text(text: str) -> tuple[str, bool]:
    """Return (text without injected sentences, flagged)."""
    kept, flagged = [], False
    for s in split_sentences(text):
        if is_injection(s):
            flagged = True
        else:
            kept.append(s)
    return " ".join(kept), flagged
