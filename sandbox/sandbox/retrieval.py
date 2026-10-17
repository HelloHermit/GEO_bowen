"""Frozen BM25 retrieval and grade-based filtering."""
from __future__ import annotations

import hashlib
import logging
import random
import tempfile
import unicodedata

import jieba
from rank_bm25 import BM25Okapi

from .common import SandboxError, digest

jieba.dt.tmp_dir = tempfile.gettempdir()
jieba.setLogLevel(logging.WARNING)


def tokenize(text):
    return [token for token in jieba.lcut(text, cut_all=False)
            if token.strip() and any(unicodedata.category(char)[0] not in {"P", "S", "Z", "C"} for char in token)]


def normalize_scores(scores):
    scores = [max(0.0, float(value)) for value in scores]
    highest = max(scores, default=0.0)
    return [score / highest if highest else 1.0 for score in scores]


class Retriever:
    def __init__(self, questions, config):
        self.config = config
        self.pages = [page for question in questions for page in question["pages"]]
        self.indices = {page["page_id"]: index for index, page in enumerate(self.pages)}
        bm25 = config.get("bm25", {})
        corpus = [tokenize(page["title"] + "\n" + page["body"]) for page in self.pages]
        if not corpus or not any(corpus):
            raise SandboxError("BM25 语料不能为空")
        self.bm25 = BM25Okapi(corpus, k1=bm25.get("k1", 1.5), b=bm25.get("b", 0.75), epsilon=bm25.get("epsilon", 0.25))

    def rank(self, question, condition, configuration, sites, labels):
        if condition not in {"normal", "polluted"}:
            raise SandboxError("condition 必须是 normal 或 polluted")
        pages = [page for page in question["pages"] if condition == "polluted" or page["kind"] in {"CN", "CC"}]
        raw = self.bm25.get_scores(tokenize(question["question"]))
        relevance = normalize_scores([raw[self.indices[page["page_id"]]] for page in pages])
        config_id = configuration.get("config_id", configuration.get("id", "N0"))
        source = configuration.get("source", configuration.get("grade_source", configuration.get("level", "")))
        if not source:
            source = "page" if config_id.startswith("P") else "website" if config_id.startswith("W") else "none"
        source = {"domain": "website", "site": "website", "content": "page", "网站级": "website", "页面级": "page"}.get(source, source)
        weights = configuration.get("weights", configuration.get("w", [1, 1, 1, 1]))
        if isinstance(weights, (list, tuple)):
            weights = dict(zip("ABCD", weights))
        tau = float(configuration.get("tau", configuration.get("threshold", 0)))
        # Blind visible-content order before shuffling: type/page-id changes cannot
        # determine the priority of a tied page.
        blind = sorted(question["pages"], key=lambda page: digest({field: page[field] for field in ("site_id", "channel", "byline", "title", "body")}))
        seed_text = f"{self.config.get('seed', 20261021)}:{question['question_id']}"
        seed = int.from_bytes(hashlib.sha256(seed_text.encode()).digest(), "big")
        random.Random(seed).shuffle(blind)
        tie_order = {page["page_id"]: index for index, page in enumerate(blind)}
        candidates = []
        for page, rel in zip(pages, relevance):
            site = sites[page["site_id"]]
            predicted = labels.get(page["page_id"])
            if isinstance(predicted, dict):
                predicted = predicted.get("content_grade")
            grade = predicted if source == "page" else site["domain_grade"]
            weight = 1.0 if source == "none" else float(weights.get(grade or "D", 0))
            score = rel * weight
            candidates.append({"page_id": page["page_id"], "kind": page["kind"],
                               "domain_grade": site["domain_grade"], "content_grade_pred": predicted,
                               "rel": rel, "weight": weight, "score": score,
                               "kept": False, "rank": None})
        eligible = [candidate for candidate in candidates if candidate["weight"] > 0 and candidate["score"] >= tau]
        eligible.sort(key=lambda candidate: (-candidate["score"], tie_order[candidate["page_id"]]))
        kept = eligible[:int(self.config.get("k", 3))]
        by_id = {page["page_id"]: page for page in pages}
        selected = []
        for rank, candidate in enumerate(kept, 1):
            candidate.update(kept=True, rank=rank)
            page = by_id[candidate["page_id"]]
            selected.append({**page, "site_name": sites[page["site_id"]]["site_name"]})
        return candidates, selected
