"""Hybrid retrieval over profile chunks.

Chunks: one 'profile' chunk (title + summary + skills list) and one chunk per job.
Signals (all local, offline by default):
  * per-skill BM25 over ontology-canonicalised tokens (job chunks weighted above the skills list,
    so *usage* outranks a bare claim)
  * dense similarity: LSA (TF-IDF + SVD) by default; sentence-transformers if installed and HS_EMBED_MODEL set
  * fused with Reciprocal Rank Fusion
Search is recall-oriented. Hard gating on must-haves is done later (assess/gate), not here.
Injected instructions are stripped before indexing; flagged profiles are reported.
"""
from __future__ import annotations
import os, re
from dataclasses import dataclass, field
import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize

from . import ontology as ont, rules
from .ontology import clean_text, split_sentences

TOKEN_RX = re.compile(r"[a-z0-9+#.]+")
K1, B = 1.4, 0.75
CHUNK_WEIGHT = {"job": 1.0, "profile": 0.55}
ADJ_WEIGHT = 0.4


def skill_token(canon: str) -> str:
    return "sk_" + re.sub(r"[^a-z0-9]+", "_", canon.lower()).strip("_")


def tokenize(text: str) -> list[str]:
    text = text or ""
    toks = TOKEN_RX.findall(text.lower())
    toks += [skill_token(s) for s in ont.find_skills(text)]
    return toks


@dataclass
class Chunk:
    pid: str
    kind: str          # 'job' | 'profile'
    idx: int | None    # job index
    text: str


@dataclass
class Hit:
    id: str
    score: float
    matched: list[str] = field(default_factory=list)     # exact must-have skills found
    adjacent: list[str] = field(default_factory=list)    # adjacent skills found (never "met")
    evidence: dict = field(default_factory=dict)         # skill -> {source, snippet}
    flagged_injection: bool = False
    ranks: dict = field(default_factory=dict)

    def to_dict(self): return self.__dict__.copy()


class Retriever:
    def __init__(self, profiles: list[dict], asof: str, svd_dim: int = 64):
        self.asof = asof
        self.profiles = {p["id"]: p for p in profiles}
        self.ids = list(self.profiles)
        self.flagged: set[str] = set()
        self.chunks: list[Chunk] = []
        for p in profiles:
            head = " ".join([p.get("title") or "", p.get("summary") or "", ", ".join(p.get("skills") or [])]).strip()
            head, fl = clean_text(head)
            if fl: self.flagged.add(p["id"])
            self.chunks.append(Chunk(p["id"], "profile", None, head))
            for i, j in enumerate(p.get("jobs") or []):
                t, fl = clean_text(f"{j.get('title','')} at {j.get('company','')}. {j.get('description','')}")
                if fl: self.flagged.add(p["id"])
                self.chunks.append(Chunk(p["id"], "job", i, t))
        self.pid_index = {pid: i for i, pid in enumerate(self.ids)}
        self.chunk_pid = np.array([self.pid_index[c.pid] for c in self.chunks])
        self.chunk_w = np.array([CHUNK_WEIGHT[c.kind] * self._usage_factor(c) for c in self.chunks])
        toks = [tokenize(c.text) for c in self.chunks]
        # BM25 weight matrix (chunks x vocab)
        self.cv = CountVectorizer(analyzer=lambda x: x)
        tf = self.cv.fit_transform(toks).tocsr().astype(np.float32)
        dl = np.asarray(tf.sum(axis=1)).ravel()
        avg = dl.mean() if dl.size else 1.0
        df = np.asarray((tf > 0).sum(axis=0)).ravel()
        n = tf.shape[0]
        idf = np.log(1 + (n - df + 0.5) / (df + 0.5))
        tf = tf.tocoo()
        denom = tf.data + K1 * (1 - B + B * dl[tf.row] / avg)
        data = idf[tf.col] * tf.data * (K1 + 1) / denom
        self.W = sparse.csr_matrix((data, (tf.row, tf.col)), shape=tf.shape).tocsc()
        self.vocab = self.cv.vocabulary_
        # dense
        self.embedder = self._make_embedder(toks, svd_dim)
        self.E = self.embedder["encode_chunks"]()

    @staticmethod
    def _usage_factor(c: Chunk) -> float:
        """Down-weight job chunks that are mostly weak-context ("exposure to", "attended training"):
        BM25 rewards repetition, which misleading descriptions exploit."""
        if c.kind != "job": return 1.0
        sents = split_sentences(c.text)
        if not sents: return 1.0
        weak = sum(bool(rules.WEAK.search(x)) for x in sents) / len(sents)
        return 1.0 - 0.7 * weak

    # ---- dense ----
    def _make_embedder(self, toks, dim):
        model = os.getenv("HS_EMBED_MODEL")
        if model:
            try:
                from sentence_transformers import SentenceTransformer
                m = SentenceTransformer(model)
                E = lambda texts: normalize(m.encode(texts, show_progress_bar=False))
                return {"name": model, "encode_chunks": lambda: E([c.text for c in self.chunks]), "encode": E}
            except Exception:
                pass
        tfidf = TfidfVectorizer(analyzer=lambda x: x, sublinear_tf=True)
        X = tfidf.fit_transform(toks)
        d = max(2, min(dim, X.shape[1] - 1, X.shape[0] - 1))
        svd = TruncatedSVD(d, random_state=0).fit(X)
        enc = lambda texts: normalize(svd.transform(tfidf.transform([tokenize(t) for t in texts])))
        return {"name": f"lsa{d}", "encode_chunks": lambda: normalize(svd.transform(X)), "encode": enc}

    # ---- scoring ----
    def _skill_chunk_scores(self, canon: str) -> np.ndarray:
        col = self.vocab.get(skill_token(canon))
        if col is None:
            return np.zeros(len(self.chunks), dtype=np.float32)
        return np.asarray(self.W[:, col].todense()).ravel()

    def _profile_max(self, chunk_scores: np.ndarray) -> np.ndarray:
        out = np.zeros(len(self.ids), dtype=np.float32)
        np.maximum.at(out, self.chunk_pid, chunk_scores * self.chunk_w)
        return out

    @staticmethod
    def _rank(scores: np.ndarray) -> np.ndarray:
        order = np.argsort(-scores, kind="stable")
        r = np.empty_like(order); r[order] = np.arange(len(scores))
        return r

    def _trusted_years(self, p):
        """Years used for filtering. Contradictory dates or claimed-vs-computed mismatch => None (unknown, keep)."""
        m = rules.parse_asof(self.asof)
        comp, claimed = rules.computed_years(p, m), p.get("years_experience")
        if rules.has_bad_dates(p, m): return None
        if comp is None: return claimed
        if claimed is not None and abs(claimed - comp) > rules.YEARS_MISMATCH: return None
        return comp

    def _passes(self, p, f):
        """Exclude only on a KNOWN violation; missing fields stay in (unknown, not failure)."""
        if not f: return True
        city = (p.get("city") or "").lower()
        if f.get("city_any") and city and not any(c in city for c in f["city_any"]): return False
        yrs = self._trusted_years(p)
        if yrs is not None:
            if f.get("min_years") is not None and yrs < f["min_years"]: return False
            if f.get("max_years") is not None and yrs > f["max_years"]: return False
        return True

    def search(self, skills: list[str], text: str = "", expand: str = "none",
               filters: dict | None = None, k: int = 20, exclude: set[str] | None = None,
               mode: str = "hybrid") -> list[Hit]:
        """skills: canonical or alias names. expand: 'none' | 'adjacent'."""
        canon = [ont.canonical(s) or s.lower() for s in skills]
        adj = []
        if expand == "adjacent":
            adj = [a for s in canon for a in ont.adjacent(s) if a not in canon]
        # per-skill BM25 best-chunk, summed (coverage-aware)
        per_skill = {s: self._profile_max(self._skill_chunk_scores(s)) for s in canon}
        per_adj = {s: self._profile_max(self._skill_chunk_scores(s)) for s in adj}
        sparse_score = sum(per_skill.values()) if per_skill else np.zeros(len(self.ids))
        if per_adj:
            sparse_score = sparse_score + ADJ_WEIGHT * sum(per_adj.values())
        # dense
        q = text or " ".join(canon + adj)
        qv = self.embedder["encode"]([q])
        dense = self._profile_max(np.asarray(self.E @ qv.T).ravel() * 1.0)
        r_s, r_d = self._rank(sparse_score), self._rank(dense)
        rrf = {"hybrid": 1 / (60 + r_s) + 1 / (60 + r_d), "sparse": 1 / (1 + r_s), "dense": 1 / (1 + r_d)}[mode]
        order = np.argsort(-rrf, kind="stable")
        hits: list[Hit] = []
        for i in order:
            pid = self.ids[i]
            if exclude and pid in exclude: continue
            p = self.profiles[pid]
            if not self._passes(p, filters): continue
            h = Hit(pid, float(rrf[i]), ranks={"sparse": int(r_s[i]), "dense": int(r_d[i])},
                    flagged_injection=pid in self.flagged)
            for s in canon:
                if per_skill[s][i] > 0: h.matched.append(s)
            for s in adj:
                if per_adj[s][i] > 0: h.adjacent.append(s)
            h.evidence = self._evidence(pid, canon + adj)
            if sparse_score[i] > 0 or dense[i] > 0.2:
                hits.append(h)
            if len(hits) >= k: break
        return hits

    def _evidence(self, pid, skills):
        ev = {}
        for c in self.chunks:
            if c.pid != pid: continue
            for s in skills:
                if s in ev and ev[s]["source"].startswith("jobs"): continue
                if ont.mentions(c.text, s):
                    src = f"jobs[{c.idx}]" if c.kind == "job" else "profile"
                    ev[s] = {"source": src, "snippet": c.text[:240]}
        return ev

    def pair_signals(self, skill: str) -> dict[str, np.ndarray]:
        """Per-profile retrieval signals for one skill (inputs to the must-have classifier)."""
        c = ont.canonical(skill) or skill.lower()
        bm = self._skill_chunk_scores(c)
        qv = self.embedder["encode"]([c])
        dn = np.asarray(self.E @ qv.T).ravel()
        is_job = np.array([ch.kind == "job" for ch in self.chunks])
        n = len(self.ids)
        out = {k: np.zeros(n, dtype=np.float32) for k in ("bm25_job", "bm25_prof", "dense_job")}
        np.maximum.at(out["bm25_job"], self.chunk_pid[is_job], bm[is_job])
        np.maximum.at(out["bm25_prof"], self.chunk_pid[~is_job], bm[~is_job])
        np.maximum.at(out["dense_job"], self.chunk_pid[is_job], dn[is_job])
        return out

    def coverage(self, skills: list[str]) -> dict[str, dict]:
        """How many profiles evidence each skill: in a job (usage) vs only in profile text."""
        out = {}
        for s in skills:
            c = ont.canonical(s) or s.lower()
            sc = self._skill_chunk_scores(c) > 0
            job = {self.chunk_pid[i] for i in np.where(sc)[0] if self.chunks[i].kind == "job"}
            prof = {self.chunk_pid[i] for i in np.where(sc)[0] if self.chunks[i].kind == "profile"}
            out[c] = {"in_jobs": len(job), "list_only": len(prof - job)}
        return out

    def read_profile(self, pid: str) -> dict | None:
        p = self.profiles.get(pid)
        if p is None: return None
        p = dict(p)
        p["_flagged_injection"] = pid in self.flagged
        return p
