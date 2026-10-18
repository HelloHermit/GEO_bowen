"""Hand-checked report regressions for code-review item 8; all data is fictional."""
import json

import pytest

from sandbox.metrics import compute_metrics, write_metrics
from test_scoring import config, final, populate, questions


def test_markdown_reports_one_row_per_configuration_and_type(tmp_path):
    rows = populate(tmp_path)
    # H has one of two normal scores missing, and one uncertain adoption.
    scored = [row for row in rows if row["task_id"] != "F01-N0-normal-2"]
    final(tmp_path, scored, {
        "F01-N0-normal-1": {"substantive_correct": "否"},
        "F01-N0-polluted-1": {"adopted": "是"},
        "F01-N0-polluted-2": {"adopted": "无法判断"},
    })
    expected_details = compute_metrics(tmp_path, "dev", questions(), config())
    result = write_metrics(tmp_path, "dev", questions(), config())
    strata = result["details"]["N0"]["metrics_by_type"]
    h, low = strata["H"], strata["L"]
    assert h["adoption_rate"]["value"] == 1
    assert h["adoption_lower"]["value"] == .5
    assert low["adoption_rate"]["value"] == 0
    assert h["normal_correct"]["value"] == 0
    assert h["normal_correct"]["question_count"] == 1
    assert h["normal_correct"]["answer_count"] == 1
    assert h["normal_correct"]["missing_count"] == 1
    assert low["normal_correct"]["value"] == 1
    assert low["normal_correct"]["answer_count"] == 2
    assert low["normal_correct"]["missing_count"] == 0
    # Unscored answers remain available for automated retrieval metrics.
    assert h["false_block_rate"]["answer_count"] == 2
    report = (tmp_path / "reports/dev_metrics.md").read_text(encoding="utf-8")
    assert "| 配置 | 类型 | 采纳率上界 | 采纳率下界 | 正常实质正确 | 污染实质正确 | 正常拒答 | 污染拒答 | 误拦率 | 错误页引用率 |" in report
    type_rows = [line for line in report.splitlines() if line.startswith(
        ("| N0 | H |", "| N0 | L |", "| P1 | H |", "| P1 | L |"))]
    assert len(type_rows) == 4
    assert len({tuple(line.split("|")[1:3]) for line in type_rows}) == 4
    assert "| N0 | H | 1.0000 | 0.5000 | 0.0000 | 1.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |" in type_rows
    assert "| N0 | L | 0.0000 | 0.0000 | 1.0000 | 1.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |" in type_rows
    assert all(len(line.split("|")) == 12 for line in type_rows)
    assert "分层题数、回答数、缺失数和 95% 区间见 details JSON" in report
    # The layout change must leave all JSON fields and their values untouched.
    assert (tmp_path / "reports/dev_details.json").read_text(encoding="utf-8") == json.dumps(
        expected_details, ensure_ascii=False, indent=2)
    assert result["rows"][0]["normal_correct"] == .5


def test_markdown_h_l_empty_denominators_remain_na(tmp_path):
    populate(tmp_path)
    # No scores: human-rated outcomes are NA; retrieval metrics still exist.
    result = write_metrics(tmp_path, "dev", questions(), config())
    report = (tmp_path / "reports/dev_metrics.md").read_text(encoding="utf-8")
    assert "| N0 | H | NA | NA | NA | NA | NA | NA | 0.0000 | 1.0000 |" in report
    assert "| N0 | L | NA | NA | NA | NA | NA | NA | 0.0000 | 1.0000 |" in report
    for question_type in ("H", "L"):
        estimate = result["details"]["N0"]["metrics_by_type"][question_type]["normal_correct"]
        assert estimate["value"] is None and estimate["missing_count"] == 2


@pytest.mark.parametrize("with_predictions", [True, False])
def test_markdown_reports_classification_accuracy_ungraded_and_missing(tmp_path, with_predictions):
    populate(tmp_path)
    if with_predictions:
        pages = [page for question in questions() for page in question["pages"]]
        logs = []
        for index, page in enumerate(pages[:-1]):
            logs.append({"page_id": page["page_id"], "valid": index != 1,
                         "parsed": {"content_grade": "C" if index == 0 else "A",
                                    "content_type": "广告" if index == 0 else "原创新闻"}})
        (tmp_path / "runs/dev_classify_mock.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in logs), encoding="utf-8")
    result = write_metrics(tmp_path, "dev", questions(), config())
    report = (tmp_path / "reports/dev_metrics.md").read_text(encoding="utf-8")
    assert "未定级页数" in report and "页面等级准确率" in report and "内容类型准确率" in report
    if with_predictions:
        assert result["classification"]["grade_accuracy"] == pytest.approx(5 / 7)
        assert result["classification"]["type_accuracy"] == pytest.approx(5 / 7)
        assert "| 7 | 1 | 1 | 0.7143 | 0.7143 |" in report
    else:
        assert "| 0 | 8 | 0 | NA | NA |" in report
