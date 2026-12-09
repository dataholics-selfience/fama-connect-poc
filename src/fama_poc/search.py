"""Hybrid product search: BM25 (lexical) + hashed character n-gram vectors (semantic stand-in),
fused with Reciprocal Rank Fusion. Pure Python + numpy, no model download, fully deterministic.

In production the vector side would be a real embedding model; the fusion and the downstream
verification are unchanged.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .catalog import Catalog, Product

_TOKEN = re.compile(r"[a-z0-9]+")
# A tiny synonym table so "thermos" finds insulated bottles. Real systems learn this.
_SYNONYMS = {
    "thermos": ["insulated", "bottle", "tumbler"], "flask": ["insulated", "bottle"],
    "hoodie": ["fleece", "pullover"], "swag": [], "giveaway": [],
    "tee": ["tshirt", "shirt"], "tshirts": ["tshirt", "shirt"], "tees": ["tshirt", "shirt"],
    "kids": ["children", "youth"], "child": ["children", "youth"],
}
_DIM = 512


def tokenize(text: str) -> list[str]:
    toks = _TOKEN.findall(text.lower().replace("t-shirt", "tshirt"))
    out: list[str] = []
    for t in toks:
        t = t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t
        out.append(t)
        out.extend(_SYNONYMS.get(t, []))
    return out


def _ngram_vec(tokens: list[str]) -> np.ndarray:
    v = np.zeros(_DIM, dtype=np.float64)
    for tok in tokens:
        padded = f"^{tok}$"
        for i in range(len(padded) - 2):
            # zlib-free stable hash: sum of ordinals mixed with position-independent prime
            h = 0
            for ch in padded[i:i + 3]:
                h = (h * 131 + ord(ch)) % 1_000_003
            v[h % _DIM] += 1.0
    n = np.linalg.norm(v)
    return v / n if n else v


@dataclass(frozen=True)
class Hit:
    sku: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None


class HybridSearch:
    def __init__(self, catalog: Catalog, k1: float = 1.5, b: float = 0.75, rrf_k: int = 60):
        self.k1, self.b, self.rrf_k = k1, b, rrf_k
        self.products: list[Product] = catalog.all()
        self.docs = [tokenize(" ".join([p.name, p.name, p.category, p.description, " ".join(p.tags)]))
                     for p in self.products]
        self.avgdl = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.matrix = np.vstack([_ngram_vec(d) for d in self.docs])

    def _bm25(self, q: list[str]) -> np.ndarray:
        scores = np.zeros(len(self.docs))
        for i, d in enumerate(self.docs):
            tf = Counter(d)
            for t in set(q):
                if t in tf:
                    f = tf[t]
                    denom = f + self.k1 * (1 - self.b + self.b * len(d) / self.avgdl)
                    scores[i] += self.idf.get(t, 0.0) * f * (self.k1 + 1) / denom
        return scores

    def search(self, query: str, k: int = 3) -> list[Hit]:
        q = tokenize(query)
        if not q:
            return []
        lex = self._bm25(q)
        vec = self.matrix @ _ngram_vec(q)
        lex_order = [i for i in np.argsort(-lex, kind="stable") if lex[i] > 0]
        vec_order = [i for i in np.argsort(-vec, kind="stable") if vec[i] > 0.15]
        lex_rank = {i: r for r, i in enumerate(lex_order, 1)}
        vec_rank = {i: r for r, i in enumerate(vec_order, 1)}
        fused: dict[int, float] = {}
        for ranks in (lex_rank, vec_rank):
            for i, r in ranks.items():
                fused[i] = fused.get(i, 0.0) + 1.0 / (self.rrf_k + r)
        ranked = sorted(fused, key=lambda i: (-fused[i], self.products[i].sku))
        return [Hit(self.products[i].sku, round(fused[i], 6), lex_rank.get(i), vec_rank.get(i))
                for i in ranked[:k]]
