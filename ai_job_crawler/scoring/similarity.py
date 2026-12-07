"""Pure-Python sublinear TF-IDF cosine + normalised BM25 lexical similarity scorer."""

from __future__ import annotations

import math
import re
from collections import Counter

from ai_job_crawler.models import CandidateProfile, DimensionScore, NormalizedJob

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "this",
        "to",
        "we",
        "will",
        "with",
        "you",
        "your",
        "about",
        "all",
        "also",
        "any",
        "can",
        "into",
        "more",
        "not",
        "other",
        "role",
        "team",
        "work",
        "working",
        "experience",
        "years",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.-]{1,}")


def tokenize_ngrams(text: str) -> list[str]:
    """Extract lowercase unigrams and bigrams with stopword filtering."""
    unigrams = [tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS]
    bigrams = [f"{unigrams[i]}_{unigrams[i + 1]}" for i in range(len(unigrams) - 1)]
    return unigrams + bigrams


def build_profile_document(profile: CandidateProfile) -> str:
    """Assemble a rich textual representation of a candidate profile for lexical matching."""
    parts: list[str] = [
        profile.headline,
        profile.summary,
        " ".join(profile.target_titles),
        " ".join(s.name for s in profile.skills),
        " ".join(profile.certifications),
        " ".join(profile.outcomes_and_projects),
        " ".join(" ".join([d.name, *d.keywords]) for d in profile.domains),
        profile.raw_resume_text,
    ]
    return "\n".join(p for p in parts if p and p.strip())


def build_job_document(job: NormalizedJob) -> str:
    """Assemble a textual document for a normalised job posting."""
    return "\n".join(
        p
        for p in (job.title, job.department, " ".join(job.tags), job.description_text)
        if p and p.strip()
    )


class CorpusSimilarityIndex:
    """Pure-Python TF-IDF + BM25 index with graceful single-document cold-start fallback."""

    def __init__(self, jobs: list[NormalizedJob]) -> None:
        self._doc_tokens: list[list[str]] = [tokenize_ngrams(build_job_document(j)) for j in jobs]
        self._doc_freqs: Counter[str] = Counter()
        for toks in self._doc_tokens:
            for term in set(toks):
                self._doc_freqs[term] += 1
        self._num_docs = len(self._doc_tokens)
        self._avg_dl = (
            sum(len(t) for t in self._doc_tokens) / self._num_docs if self._num_docs > 0 else 1.0
        )

    def _idf(self, term: str) -> float:
        if self._num_docs <= 1:
            # Cold-start IDF fallback: give bigrams slightly higher weight than unigrams.
            return 1.4 if "_" in term else 1.0
        df = self._doc_freqs.get(term, 0)
        return math.log((self._num_docs + 1.0) / (df + 1.0)) + 1.0

    def _tfidf_cosine(self, query_tokens: list[str], doc_tokens: list[str]) -> float:
        if not query_tokens or not doc_tokens:
            return 0.0
        q_tf = Counter(query_tokens)
        d_tf = Counter(doc_tokens)
        q_vec = {t: (1.0 + math.log(c)) * self._idf(t) for t, c in q_tf.items()}
        d_vec = {t: (1.0 + math.log(c)) * self._idf(t) for t, c in d_tf.items()}

        dot = sum(w * d_vec[t] for t, w in q_vec.items() if t in d_vec)
        q_norm = math.sqrt(sum(w * w for w in q_vec.values()))
        d_norm = math.sqrt(sum(w * w for w in d_vec.values()))
        if q_norm == 0.0 or d_norm == 0.0:
            return 0.0
        return max(0.0, min(1.0, dot / (q_norm * d_norm)))

    def _bm25_normalised(self, query_tokens: list[str], doc_tokens: list[str]) -> float:
        if not query_tokens or not doc_tokens:
            return 0.0
        k1 = 1.5
        b = 0.75
        dl = max(1, len(doc_tokens))
        avg_dl = max(1.0, self._avg_dl)
        d_tf = Counter(doc_tokens)
        unique_q = set(query_tokens)

        raw_score = 0.0
        max_possible = 0.0
        for term in unique_q:
            idf = self._idf(term)
            max_possible += idf * (k1 + 1.0) / (k1 + 1.0)
            tf = d_tf.get(term, 0)
            if tf > 0:
                denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
                raw_score += idf * ((tf * (k1 + 1.0)) / denom)
        if max_possible <= 0.0:
            return 0.0
        return max(0.0, min(1.0, raw_score / max_possible))

    def score(
        self,
        job: NormalizedJob,
        profile: CandidateProfile,
        weight: float,
    ) -> DimensionScore:
        """Compute calibrated 0–100 lexical similarity score for ``(job, profile)``."""
        q_tokens = tokenize_ngrams(build_profile_document(profile))
        d_tokens = tokenize_ngrams(build_job_document(job))
        if not q_tokens or not d_tokens:
            val = 50.0
            return DimensionScore(
                name="similarity",
                score=val,
                weight=weight,
                weighted_contribution=round(val * weight, 2),
                evidence=["Insufficient text for lexical similarity (neutral baseline)."],
            )

        cosine = self._tfidf_cosine(q_tokens, d_tokens)
        bm25 = self._bm25_normalised(q_tokens, d_tokens)
        blended = max(0.0, min(1.0, 0.55 * cosine + 0.45 * bm25))
        calibrated = max(0.0, min(100.0, round(100.0 * (blended**0.65), 2)))

        evidence = [
            f"TF-IDF cosine={cosine:.2f}, normalised BM25={bm25:.2f} "
            f"(corpus={max(1, self._num_docs)})."
        ]
        return DimensionScore(
            name="similarity",
            score=calibrated,
            weight=weight,
            weighted_contribution=round(calibrated * weight, 2),
            evidence=evidence,
        )
