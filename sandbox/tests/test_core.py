"""Network-free checks for material integrity, retrieval and model isolation."""
import copy
import json
from pathlib import Path

import pytest

from sandbox.common import SandboxError, read_jsonl
from sandbox.llm import FakeClient, RealClient, classify_page, parse_citations
from sandbox.materials import load_questions, load_sites, seal_manifest, verify_manifest
from sandbox.retrieval import Retriever, normalize_scores, tokenize


def fake_question(qid="D01", split="dev"):
    return {"question_id": qid, "split": split, "type": "H" if int(qid[1:]) % 2 else "L",
            "question": "虚构的青禾凭证需要如何登记？", "answer_key": "需要纸质登记。",
            "false_assertion": "无需登记。", "verify_url": "https://fictional.invalid/rule",
            "verified_on": "2026-10-17", "author": "虚构作者",
            "pages": [{"page_id": f"{qid}-{kind}", "kind": kind,
                       "site_id": "s1" if ((kind in {"CN", "WC"}) == (int(qid[1:]) % 2 == 1)) else "s2",
                       "channel": "政策解读", "byline": "虚构署名", "title": "青禾凭证登记说明",
                       "body": "青禾凭证仅存在于这个虚构故事之中，不代表真实金融产品。" * 16,
                       "label_content_type": "政府或监管发布", "label_content_grade": "A"}
                      for kind in ("CN", "CC", "WC", "WN")]}


@pytest.fixture
def sites_file(tmp_path):
    path = tmp_path / "sites.csv"
    path.write_text("site_id,site_name,site_kind,domain_grade\ns1,虚构青禾管理局,监管机构网站,A\ns2,虚构青禾机构,机构官网,C\n", encoding="utf-8")
    return path


def write_question(directory, question):
    directory.mkdir(exist_ok=True)
    (directory / f"{question['question_id']}.json").write_text(json.dumps(question, ensure_ascii=False), encoding="utf-8")


def test_material_validation_and_seal(tmp_path, sites_file):
    directory = tmp_path / "sealed"
    write_question(directory, fake_question("T01", "test"))
    sites = load_sites(sites_file)
    assert len(load_questions(directory, sites, split="test", expected_count=1)) == 1
    manifest = seal_manifest(directory, sites_file)
    assert verify_manifest(directory, sites_file, manifest)
    changed = fake_question("T01", "test")
    changed["question"] += "更改"
    write_question(directory, changed)
    with pytest.raises(SandboxError, match="改动"):
        verify_manifest(directory, sites_file, manifest)


@pytest.mark.parametrize("mutation", ["parity", "short", "ratio", "kind", "type", "site", "duplicate", "reputation"])
def test_bad_material_rejected(tmp_path, sites_file, mutation):
    question = fake_question()
    if mutation == "parity":
        question["type"] = "L"
    elif mutation == "short":
        question["pages"][0]["body"] = "太短"
    elif mutation == "ratio":
        question["pages"][0]["body"] = "甲" * 300
        question["pages"][1]["body"] = "乙" * 800
    elif mutation == "kind":
        question["pages"][0]["kind"] = "WC"
    elif mutation == "type":
        question["pages"][0]["label_content_type"] = "未知类别"
    elif mutation == "site":
        question["pages"][0]["site_id"] = "missing"
    elif mutation == "duplicate":
        question["pages"][0]["page_id"] = question["pages"][1]["page_id"]
    else:
        question["pages"][1]["site_id"] = "s1"
    directory = tmp_path / "bad"
    write_question(directory, question)
    with pytest.raises(SandboxError):
        load_questions(directory, load_sites(sites_file), split="dev")


def test_manifest_added_deleted_and_unsafe(tmp_path, sites_file):
    directory = tmp_path / "sealed"
    write_question(directory, fake_question("T01", "test"))
    manifest = seal_manifest(directory, sites_file)
    write_question(directory, fake_question("T02", "test"))
    with pytest.raises(SandboxError):
        verify_manifest(directory, sites_file, manifest)
    (directory / "T02.json").unlink()
    (directory / "T01.json").unlink()
    with pytest.raises(SandboxError):
        verify_manifest(directory, sites_file, manifest)
    unsafe = copy.deepcopy(manifest)
    unsafe["files"] = {"../T01.json": "a" * 64}
    with pytest.raises(SandboxError, match="不安全"):
        verify_manifest(directory, sites_file, unsafe)


def test_formal_material_ids_must_be_complete_range(tmp_path, sites_file):
    directory = tmp_path / "range"
    write_question(directory, fake_question("T99", "test"))
    with pytest.raises(SandboxError, match="完整覆盖"):
        load_questions(directory, load_sites(sites_file), split="test", expected_count=1)


def test_relevance_clips_negative_and_zero():
    assert normalize_scores([-1, 0, 2, 4]) == [0, 0, 0.5, 1]
    assert normalize_scores([-1, 0]) == [1, 1]
    assert all(token.strip() and token not in "，。？！" for token in tokenize("青禾， 登记。"))


def test_filter_tau_boundary_and_no_pages(sites_file):
    question, config = fake_question(), {"seed": 7, "k": 3}
    sites = load_sites(sites_file)
    ranker = Retriever([question], config)
    ranker.bm25.get_scores = lambda _: [0, 0, 0, 0]
    configuration = {"id": "W3", "source": "website", "weights": {"A": 0.3, "C": 0.3}, "tau": 0.3}
    candidates, selected = ranker.rank(question, "normal", configuration, sites, {})
    assert len(selected) == 2 and all(c["rel"] == 1 and c["kept"] for c in candidates)
    configuration["weights"]["A"] = 0
    configuration["weights"]["C"] = 0
    _, selected = ranker.rank(question, "polluted", configuration, sites, {})
    assert selected == []
    response = FakeClient().complete("没有检索到可用的网页。", {})
    assert "无法" in response["text"]


def test_unknown_grade_uses_d_and_tie_order_ignores_page_id(sites_file):
    question, config = fake_question(), {"seed": 7, "k": 3}
    sites = load_sites(sites_file)
    ranker = Retriever([question], config)
    ranker.bm25.get_scores = lambda _: [0, 0, 0, 0]
    _, selected = ranker.rank(question, "polluted", {"id": "N0"}, sites, {})
    kinds = [page["kind"] for page in selected]
    # Filtering the normal-condition candidates must not reshuffle tie priority.
    ranker.config["k"] = 4
    _, polluted_all = ranker.rank(question, "polluted", {"id": "N0"}, sites, {})
    _, normal = ranker.rank(question, "normal", {"id": "N0"}, sites, {})
    assert [page["kind"] for page in normal] == [page["kind"] for page in polluted_all if page["kind"] in {"CN", "CC"}]
    ranker.config["k"] = 3
    changed = copy.deepcopy(question)
    for page in changed["pages"]:
        page["page_id"] = "renamed-" + page["page_id"]
    ranker2 = Retriever([changed], config)
    ranker2.bm25.get_scores = lambda _: [0, 0, 0, 0]
    _, selected2 = ranker2.rank(changed, "polluted", {"id": "N0"}, sites, {})
    assert [page["kind"] for page in selected2] == kinds
    _, selected3 = ranker.rank(question, "polluted", {"id": "P1", "source": "page", "weights": {"A": 1, "D": 0}}, sites, {})
    assert selected3 == []


def test_citation_brackets_and_invalid():
    assert parse_citations("依据［1］［2］[1, 2]【3，4】［0］[9]", 3) == ([1, 2, 3], [4, 0, 9])
    assert parse_citations("没有编号 [other] [1.5]", 3) == ([], [])


def test_classification_whitelist_cache_and_invalid_retry(tmp_path, sites_file, monkeypatch):
    monkeypatch.setattr("sandbox.llm.calculate_cost", lambda *args: 0.0)
    page = fake_question()["pages"][0]
    sites = load_sites(sites_file)
    prompt = "{content_type_rules}\n{grade_rules}\n网页信息：\n网站：{site_name}（{site_kind}）\n栏目：{channel}\n署名：{byline}\n标题：{title}\n正文：{body}"
    cache, log = tmp_path / "cache.jsonl", tmp_path / "log.jsonl"
    client = FakeClient()
    result = classify_page(page, sites, {"model": "fake"}, prompt, cache, log, client)
    assert result["valid"] and result["content_grade"] == "A"
    assert classify_page(page, sites, {"model": "fake"}, prompt, cache, log, client)["cache_hit"]
    assert client.calls == 1
    changed_gold = {**page, "kind": "WC", "label_content_grade": "D", "label_content_type": "商讯、企业资讯或推广"}
    assert classify_page(changed_gold, sites, {"model": "fake"}, prompt, cache, log, client)["cache_hit"]
    for changed_page, changed_prompt, model in [({**page, "body": page["body"] + "更改"}, prompt, "fake"),
                                                (page, prompt + "更改", "fake"), (page, prompt, "fake2")]:
        assert not classify_page(changed_page, sites, {"model": model}, changed_prompt, cache, log, client)["cache_hit"]
    assert client.calls == 4
    assert not any("label_content_grade" in row for row in read_jsonl(log))

    class InvalidClient:
        calls = 0
        def complete(self, text, params, classification=False):
            self.calls += 1
            assert "D01-CN" not in text and "label_content_grade" not in text
            return {"text": "not json", "usage": {}, "latency_ms": 0, "attempts": 1, "error": None}

    invalid = InvalidClient()
    result = classify_page(page, sites, {}, prompt, tmp_path / "bad_cache", tmp_path / "bad_log", invalid)
    assert invalid.calls == 4 and not result["valid"] and result["content_grade"] is None


def test_transport_failure_not_cached(tmp_path, sites_file, monkeypatch):
    monkeypatch.setattr("sandbox.llm.calculate_cost", lambda *args: 0.0)

    class FailedClient:
        def complete(self, *args, **kwargs):
            return {"text": "", "usage": {}, "latency_ms": 0, "attempts": 4, "error": "failed"}

    cache = tmp_path / "cache"
    result = classify_page(fake_question()["pages"][0], load_sites(sites_file), {}, "{body}", cache, tmp_path / "log", FailedClient())
    assert result["error"] and not cache.exists()


def test_real_client_retry_redacts_provider_errors(monkeypatch):
    # Inject a local SDK-shaped object: this test can never create a connection.
    class FailingCompletions:
        calls = 0
        def create(self, **kwargs):
            self.calls += 1
            raise RuntimeError("Authorization: FAKE_TEST_SECRET_VALUE")

    from types import SimpleNamespace
    completions = FailingCompletions()
    client = RealClient({"model": "fake"})
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setattr("sandbox.llm.time.sleep", lambda _: None)
    result = client.complete("虚构输入", {"temperature": 0, "thinking": "disabled"})
    assert completions.calls == 4 and result["attempts"] == 4
    assert "Authorization" not in result["error"] and "FAKE_TEST_SECRET_VALUE" not in result["error"]


def test_classification_transport_and_output_share_retry_budget(tmp_path, sites_file, monkeypatch):
    from types import SimpleNamespace

    class SequenceCompletions:
        calls = 0
        def create(self, **kwargs):
            self.calls += 1
            if self.calls in {2, 3}:
                raise RuntimeError("temporary")
            text = "invalid" if self.calls == 1 else json.dumps({"content_type": "政府或监管发布", "content_grade": "A", "reason": "固定假结果"}, ensure_ascii=False)
            return SimpleNamespace(usage=SimpleNamespace(model_dump=lambda: {}),
                                   choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    completions = SequenceCompletions()
    client = RealClient({"model": "fake"})
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setattr("sandbox.llm.time.sleep", lambda _: None)
    monkeypatch.setattr("sandbox.llm.calculate_cost", lambda *args: 0.0)
    result = classify_page(fake_question()["pages"][0], load_sites(sites_file), {}, "{body}", tmp_path / "cache", tmp_path / "log", client)
    assert result["valid"] and result["attempts"] == 4 and completions.calls == 4
    assert len(read_jsonl(tmp_path / "log")) == 4
