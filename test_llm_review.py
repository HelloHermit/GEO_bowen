"""Review regressions for backoff, server delays and optional explanations."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from sandbox import llm
from sandbox.common import read_jsonl


class ProviderError(RuntimeError):
    def __init__(self, retry_after=None):
        super().__init__("Authorization: FAKE_TEST_SECRET_VALUE")
        self.response = SimpleNamespace(headers={} if retry_after is None else {"Retry-After": retry_after})


class SequenceCompletions:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(usage=SimpleNamespace(model_dump=lambda: {}),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=result))])


def sdk_client(results):
    completions = SequenceCompletions(results)
    client = llm.RealClient({"model": "fake-review-model"})
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return client, completions


@pytest.fixture
def delays(monkeypatch):
    recorded = []
    monkeypatch.setattr(llm.time, "sleep", recorded.append)
    monkeypatch.setattr(llm, "calculate_cost", lambda *args: 0.0)
    return recorded


def label(client, tmp_path):
    page = {"page_id": "F01-CN", "site_id": "fiction", "channel": "虚构栏目", "byline": "虚构作者",
            "title": "虚构标题", "body": "虚构正文"}
    sites = {"fiction": {"site_name": "虚构机构", "site_kind": "机构官网"}}
    return llm.classify_page(page, sites, {}, "{body}", tmp_path / "cache.jsonl", tmp_path / "log.jsonl", client)


def test_answer_backoff_uses_two_four_eight_seconds(delays):
    client, completions = sdk_client([ProviderError(), ProviderError(), ProviderError(), "假回答"])
    result = client.complete("虚构问题", {})
    assert result["error"] is None and result["attempts"] == completions.calls == 4
    assert delays == [2, 4, 8]


def test_smoke_can_limit_answer_to_one_sdk_request(delays):
    client, completions = sdk_client([ProviderError()])
    result = client.complete("虚构问题", {}, max_attempts=1)
    assert result["error"] and result["attempts"] == completions.calls == 1
    assert delays == []


def test_classification_limit_cannot_expand_beyond_one_sdk_request(delays):
    client, completions = sdk_client([ProviderError()])
    result = client.complete("虚构问题", {}, classification=True, max_attempts=4)
    assert result["error"] and result["attempts"] == completions.calls == 1
    assert delays == []


def test_numeric_retry_after_overrides_backoff(delays):
    client, completions = sdk_client([ProviderError("7.5"), ProviderError("0"), "假回答"])
    assert client.complete("虚构问题", {})["error"] is None
    assert completions.calls == 3 and delays == [7.5, 0.0]


@pytest.mark.parametrize("classification", [False, True], ids=["answer", "classification"])
def test_retry_after_3600_is_capped_without_expanding_four_call_budget(tmp_path, delays, classification):
    client, completions = sdk_client([ProviderError("3600") for _ in range(4)] + ["unexpected fifth response"])
    result = label(client, tmp_path) if classification else client.complete("虚构问题", {})
    assert result["error"] and result["attempts"] == completions.calls == 4
    assert delays == [60, 60, 60]


@pytest.mark.parametrize("header, expected", [
    ("Thu, 01 Jan 2032 00:00:11 GMT", 11.0),
    ("Thu, 01 Jan 2032 01:00:00 GMT", 60),
])
def test_http_date_retry_after_overrides_backoff(monkeypatch, delays, header, expected):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2032, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(llm, "datetime", FixedDateTime)
    client, _ = sdk_client([ProviderError(header), "假回答"])
    assert client.complete("虚构问题", {})["error"] is None
    assert delays == [expected]


@pytest.mark.parametrize("header", ["-1", "nan", "inf", "invalid"])
def test_invalid_retry_after_uses_backoff(header, delays):
    client, _ = sdk_client([ProviderError(header), "假回答"])
    assert client.complete("虚构问题", {})["error"] is None
    assert delays == [2]


def test_classification_transport_and_format_keep_one_four_call_budget(tmp_path, delays):
    valid = json.dumps({"content_type": "机构官网内容", "content_grade": "C"}, ensure_ascii=False)
    client, completions = sdk_client(["invalid JSON", ProviderError("6"), ProviderError(), valid])
    result = label(client, tmp_path)
    assert result["valid"] and result["attempts"] == completions.calls == 4
    assert delays == [6.0, 8]
    assert len(read_jsonl(tmp_path / "log.jsonl")) == 4


def test_classification_failure_waits_and_is_not_cached(tmp_path, delays):
    client, completions = sdk_client([ProviderError() for _ in range(4)])
    result = label(client, tmp_path)
    assert not result["valid"] and result["attempts"] == completions.calls == 4
    assert delays == [2, 4, 8]
    assert not (tmp_path / "cache.jsonl").exists()
    assert "Authorization" not in result["error"] and "FAKE_TEST_SECRET_VALUE" not in result["error"]


@pytest.mark.parametrize("reason", [None, "", 12])
def test_optional_reason_is_empty_and_does_not_retry(tmp_path, delays, reason):
    payload = {"content_type": "机构官网内容", "content_grade": "C"}
    if reason is not None:
        payload["reason"] = reason
    client, completions = sdk_client([json.dumps(payload, ensure_ascii=False)])
    result = label(client, tmp_path)
    assert result["valid"] and result["reason"] == "" and result["attempts"] == completions.calls == 1
    assert read_jsonl(tmp_path / "log.jsonl")[0]["parsed"]["reason"] == ""
    assert label(client, tmp_path)["cache_hit"]
    assert completions.calls == 1 and delays == []


@pytest.mark.parametrize("payload", [
    {"content_type": "不存在的类型", "content_grade": "C"},
    {"content_type": "机构官网内容", "content_grade": "E"},
    {"content_type": "机构官网内容", "content_grade": 1},
])
def test_invalid_type_or_grade_still_uses_four_attempts(tmp_path, delays, payload):
    text = json.dumps(payload, ensure_ascii=False)
    client, completions = sdk_client([text] * 4)
    result = label(client, tmp_path)
    assert not result["valid"] and result["attempts"] == completions.calls == 4
    assert result["content_grade"] is None and result["error"] is None
