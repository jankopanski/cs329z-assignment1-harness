"""Problem 3 (bm25): Inverted index and Okapi BM25 ranking."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import heapq
import math

from cs329z_hw1.tokenizer import tokenize

K1: float = 1.5
B: float = 0.75


@dataclass(slots=True)
class BM25Index:
    """Inverted index storing postings lists, document normalization factors, and term IDFs.

    Attributes:
        num_docs: Total number of documents in the corpus (N), including empty documents.
        avgdl: Mean document length in tokens across all N documents (sum(|d|) / N).
        doc_norms: Precomputed per-document length-normalization denominator term,
            indexed by doc_id: doc_norms[d] = k1 * (1 - b + b * (|d| / avgdl)).
        idf: Mapping from each unique vocabulary term t to its Lucene inverse document
            frequency: ln((N - n_t + 0.5) / (n_t + 0.5) + 1), where n_t = len(postings[t]).
        postings: Inverted index mapping each unique term t to a list of (doc_id, tf)
            pairs for every document containing t, where tf = f(t, d) is the count of t in d.
    """

    num_docs: int
    avgdl: float
    doc_norms: list[float]
    idf: dict[str, float]
    postings: dict[str, list[tuple[int, int]]]


def build_bm25_index(docs: list[str]) -> BM25Index:
    """Build an inverted index over ``docs`` using ``cs329z_hw1.tokenizer.tokenize``."""
    num_docs = len(docs)
    doc_lengths: list[int] = [0] * num_docs
    postings: dict[str, list[tuple[int, int]]] = {}
    total_tokens = 0

    for doc_id, text in enumerate(docs):
        tokens = tokenize(text)
        length = len(tokens)
        doc_lengths[doc_id] = length
        total_tokens += length
        if length:
            for term, tf in Counter(tokens).items():
                plist = postings.get(term)
                if plist is None:
                    postings[term] = [(doc_id, tf)]
                else:
                    plist.append((doc_id, tf))

    avgdl = (total_tokens / num_docs) if num_docs > 0 else 0.0
    if avgdl > 0.0:
        doc_norms = [K1 * (1.0 - B + B * (dl / avgdl)) for dl in doc_lengths]
    else:
        doc_norms = [K1 * (1.0 - B) for _ in doc_lengths]

    idf: dict[str, float] = {}
    for term, plist in postings.items():
        df = len(plist)
        idf[term] = math.log((num_docs - df + 0.5) / (df + 0.5) + 1.0)

    return BM25Index(
        num_docs=num_docs,
        avgdl=avgdl,
        doc_norms=doc_norms,
        idf=idf,
        postings=postings,
    )


def search_bm25(index: BM25Index, query: str, k: int) -> list[tuple[int, float]]:
    """Return top-k ``(doc_id, score)`` pairs for ``query``, sorted by (-score, doc_id)."""
    if k <= 0 or index.num_docs == 0:
        return []

    query_terms = list(dict.fromkeys(tokenize(query)))
    if not query_terms:
        return []

    postings = index.postings
    idf_map = index.idf
    doc_norms = index.doc_norms
    k1_plus_1 = K1 + 1.0

    scores: dict[int, float] = {}
    for term in query_terms:
        plist = postings.get(term)
        if not plist:
            continue
        term_idf = idf_map[term]
        for doc_id, tf in plist:
            contrib = term_idf * tf * k1_plus_1 / (tf + doc_norms[doc_id])
            scores[doc_id] = scores.get(doc_id, 0.0) + contrib

    if not scores:
        return []

    ranked = heapq.nsmallest(k, scores.items(), key=lambda pair: (-pair[1], pair[0]))
    return [(int(doc_id), float(score)) for doc_id, score in ranked]
