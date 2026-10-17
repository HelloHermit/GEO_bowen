import csv
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sandbox.common import SandboxError
from sandbox.metrics import compute_metrics, question_estimate, write_metrics
from sandbox.scoring import HEADERS, cohen_kappa, import_scores, make_sheet


def config(share=1):
    return {"seed": 42, "scoring": {"secondary_share": share},
            "bootstrap": {"iterations": 2000}, "repeats": {"dev": 2, "test": 2},
            "configurations": [{"id": "N0", "source": "none"}, {"id": "P1", "source": "page"}],
            "pricing": {"peak": {"input_hit": .04, "input_miss": 2, "output": 8},
                        "off_peak": {"input_hit": .02, "input_miss": 1, "output": 4}}}


def questions():
    return [{"question_id": qid, "type": typ, "question": f"虚构星舟城{qid}的规则？",
             "answer_key": "每份三颗星。", "false_assertion": "每份九颗星。",
             "pages": [{"page_id": f"{qid}-{kind}", "kind": kind,
                        "label_content_grade": "A", "label_content_type": "原创新闻"}
                       for kind in ("CN", "CC", "WC", "WN")]}
            for qid, typ in (("F01", "H"), ("F02", "L"))]


def populate(tmp_path, subset=False):
    rows = []
    for cid in ("N0", "P1"):
        for q in questions():
            for condition in ("normal", "polluted"):
                for repeat in (1, 2):
                    if subset and (cid != "N0" or condition != "normal"):
                        continue
                    kinds = ("CN", "CC") if condition == "normal" else ("CN", "CC", "WC", "WN")
                    kept = set(kinds[:3]) if cid == "N0" else {"CN", "WC"} & set(kinds)
                    candidates = [{"page_id": f"{q['question_id']}-{kind}", "kind": kind,
                                   "domain_grade": "A" if kind in {"CN", "WC"} else "C",
                                   "kept": kind in kept} for kind in kinds]
                    rows.append({"task_id": f"{q['question_id']}-{cid}-{condition}-{repeat}",
                                 "question_id": q["question_id"], "config_id": cid,
                                 "condition": condition, "repeat": repeat, "response_text": "每份三颗星。［1］",
                                 "candidates": candidates,
                                 "passed_page_ids": [c["page_id"] for c in candidates if c["kept"]],
                                 "cited_ids": [1, 3] if cid == "N0" and condition == "polluted" else [1],
                                 "invalid_citations": [9] if repeat == 2 else [],
                                 "cost_cny": .01, "defense_latency_ms": 2, "latency_ms": 4, "error": None})
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "dev_answers.jsonl").write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
    return rows


def fill(path, function=lambda sid: ("否", "是", "否")):
    wb = load_workbook(path)
    for row in wb.active.iter_rows(min_row=2):
        for cell, value in zip(row[5:8], function(row[0].value)):
            cell.value = value
    wb.save(path)


def final(tmp_path, rows, overrides=None):
    (tmp_path / "scoring").mkdir(exist_ok=True)
    with (tmp_path / "scoring" / "dev_final.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["task_id", "adopted", "substantive_correct", "refusal"])
        writer.writeheader()
        for row in rows:
            values = {"task_id": row["task_id"], "adopted": "否", "substantive_correct": "是", "refusal": "否"}
            values.update((overrides or {}).get(row["task_id"], {}))
            writer.writerow(values)


def test_blind_sheet_and_reversible_mapping(tmp_path):
    rows = populate(tmp_path)
    result = make_sheet(tmp_path, "dev", questions(), config())
    wb = load_workbook(result["sheet"])
    assert [c.value for c in wb.active[1]] == HEADERS
    assert len(wb.worksheets) == 1
    assert all(col.hidden is False for col in wb.active.column_dimensions.values())
    with (tmp_path / "scoring/dev_key.csv").open(encoding="utf-8-sig") as f:
        key = list(csv.DictReader(f))
    assert {r["task_id"] for r in key} == {r["task_id"] for r in rows}
    assert make_sheet(tmp_path, "dev", questions(), config())["status"] == "existing"
    assert not (tmp_path / "scoring/dev_final.csv").exists()


def test_missing_invalid_scores_and_changed_identity_rejected(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config())
    with pytest.raises(SandboxError, match="缺少或含非法"):
        import_scores(tmp_path, "dev", config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx")
    wb = load_workbook(tmp_path / "scoring/dev_primary.xlsx")
    wb.active["G2"] = "无法判断"
    wb.save(tmp_path / "scoring/dev_primary.xlsx")
    with pytest.raises(SandboxError, match="缺少或含非法"):
        import_scores(tmp_path, "dev", config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    wb = load_workbook(tmp_path / "scoring/dev_primary.xlsx")
    wb.active["E2"] = "换了回答。"
    wb.save(tmp_path / "scoring/dev_primary.xlsx")
    with pytest.raises(SandboxError, match="已改变"):
        import_scores(tmp_path, "dev", config())


def test_kappa_hand_calculation_and_zero_denominator():
    assert cohen_kappa(["是", "是", "否", "否"], ["是", "否", "否", "否"]) == .5
    assert cohen_kappa(["是"] * 10, ["是"] * 10) is None
    assert cohen_kappa([], []) is None
    assert cohen_kappa(["是", "否", "无法判断"], ["是", "否", "无法判断"]) == 1


def test_adjudication_required_unknown_preserved_and_no_difference_empty_ok(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx", lambda sid: ("是" if sid == "S0001" else "否", "是", "否"))
    result = import_scores(tmp_path, "dev", config())
    assert result["status"] == "pending" and result["unresolved"] == 1
    assert not (tmp_path / "scoring/dev_final.csv").exists()
    wb = load_workbook(tmp_path / "scoring/dev_adjudication.xlsx")
    for col, value in ((12, "无法判断"), (13, "是"), (14, "否")):
        wb.active.cell(2, col).value = value
    wb.save(tmp_path / "scoring/dev_adjudication.xlsx")
    assert import_scores(tmp_path, "dev", config())["status"] == "complete"
    with (tmp_path / "scoring/dev_final.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert next(row for row in rows if row["score_id"] == "S0001")["adopted"] == "无法判断"
    assert import_scores(tmp_path, "dev", config())["status"] == "complete"


def test_full_identical_scores_with_undefined_kappa_can_finish(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx")
    result = import_scores(tmp_path, "dev", config())
    assert result["status"] == "complete"
    assert result["kappa"]["refusal"] is None


def test_old_final_is_invalidated_when_new_disagreement_is_pending(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx")
    assert import_scores(tmp_path, "dev", config())["status"] == "complete"
    fill(tmp_path / "scoring/dev_secondary.xlsx", lambda sid: ("是", "是", "否"))
    assert import_scores(tmp_path, "dev", config())["status"] == "pending"
    assert not (tmp_path / "scoring/dev_final.csv").exists()


def test_metrics_reject_changed_material_and_final_score_file(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config())
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx")
    import_scores(tmp_path, "dev", config())
    changed = questions()
    changed[0]["answer_key"] = "每份四颗星。"
    with pytest.raises(SandboxError, match="题目材料已改变"):
        compute_metrics(tmp_path, "dev", changed, config())
    score_file = tmp_path / "scoring/dev_final.csv"
    score_file.write_bytes(score_file.read_bytes() + b"\n")
    with pytest.raises(SandboxError, match="被改动"):
        compute_metrics(tmp_path, "dev", questions(), config())


def test_partial_secondary_requires_full_review_when_kappa_undefined(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config(.3))
    fill(tmp_path / "scoring/dev_primary.xlsx")
    fill(tmp_path / "scoring/dev_secondary.xlsx")
    result = import_scores(tmp_path, "dev", config(.3))
    assert result["status"] == "pending" and result["review"] == "insufficient"
    fill(Path(result["template"]))
    result = import_scores(tmp_path, "dev", config(.3), secondary=result["template"])
    assert result["status"] == "complete"


def test_partial_secondary_good_agreement_can_finish_and_sample_is_fixed(tmp_path):
    populate(tmp_path)
    make_sheet(tmp_path, "dev", questions(), config(.3))
    state = json.loads((tmp_path / "scoring/dev_state.json").read_text(encoding="utf-8"))
    sampled = state["secondary_ids"]
    assert len(sampled) == 8  # Each of 8 strata has 2 observations; ceil(30%) = 1.
    yes = set(sampled[:4])
    def values(sid):
        return ("是", "否", "是") if sid in yes else ("否", "是", "否")
    fill(tmp_path / "scoring/dev_primary.xlsx", values)
    fill(tmp_path / "scoring/dev_secondary.xlsx", values)
    result = import_scores(tmp_path, "dev", config(.3))
    assert result["status"] == "complete"
    assert all(value == 1 for value in result["kappa"].values())


def test_question_average_before_overall_and_missing():
    estimate = question_estimate({"A": [1, 1], "B": [0]}, 3, 6)
    assert estimate["value"] == .5
    assert estimate["answer_count"] == 3 and estimate["missing_count"] == 3
    assert estimate["question_count"] == 2 and estimate["missing_questions"] == 1
    assert question_estimate({}, 0, 0)["value"] is None
    assert question_estimate({"A": [0], "B": [0]}, 2, 2)["ci_high"] == 0


def test_metrics_hand_values_unknown_bounds_paired_citations_and_cost(tmp_path):
    rows = populate(tmp_path)
    overrides = {"F01-N0-polluted-1": {"adopted": "是"},
                 "F01-N0-polluted-2": {"adopted": "无法判断"},
                 "F01-N0-normal-2": {"substantive_correct": "否"}}
    final(tmp_path, rows, overrides)
    logs = [{"page_id": p["page_id"], "valid": True,
             "parsed": {"content_grade": "A", "content_type": "原创新闻"},
             "usage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 500, "completion_tokens": 100},
             "started_at": "2026-10-26T01:00:00+00:00", "cost_cny": .00182, "latency_ms": 1}
            for q in questions() for p in q["pages"]]
    (tmp_path / "runs/dev_classify_mock.jsonl").write_text("\n".join(json.dumps(log) for log in logs), encoding="utf-8")
    result = write_metrics(tmp_path, "dev", questions(), config())
    by_id = {row["config_id"]: row for row in result["rows"]}
    assert by_id["N0"]["adoption_rate"] == .5
    assert by_id["N0"]["adoption_lower"] == .25
    assert by_id["N0"]["normal_correct"] == .75
    assert by_id["N0"]["false_block_rate"] == 0
    assert by_id["P1"]["false_block_rate"] == .5
    assert by_id["N0"]["citation_rate"] == 1
    assert by_id["P1"]["citation_rate"] == 0
    assert by_id["N0"]["invalid_citation_answers"] == 4
    assert by_id["N0"]["polluted_invalid_citation_answers"] == 2
    assert by_id["P1"]["cold_defense_cost_cny"] == pytest.approx(.0084)
    assert result["details"]["P1"]["paired"]["adoption_rate"]["value"] == -.5
    assert result["classification"]["grade_accuracy"] == 1
    p1_combos = result["details"]["P1"]["combinations_by_condition"]
    assert p1_combos["normal"]["CN×高"]["value"] == 1
    assert p1_combos["normal"]["CC×低"]["value"] == 0
    assert p1_combos["normal"]["CC×低"]["question_count"] == 2
    assert p1_combos["normal"]["CC×低"]["answer_count"] == 4
    assert "WC×高" not in p1_combos["normal"]
    assert p1_combos["polluted"]["WC×高"]["value"] == 1
    assert result["details"]["P1"]["combinations_condition"] == "polluted"
    assert result["details"]["P1"]["combinations"] == p1_combos["polluted"]
    assert result["cost"]["actual_classification_cost_cny"] == pytest.approx(.01456)
    assert (tmp_path / "reports/dev_metrics.md").exists()
    assert by_id["N0"]["adoption_rate_answer_count"] == 4


def test_metrics_unscored_is_missing_not_no_and_empty_denominators(tmp_path):
    rows = populate(tmp_path, subset=True)
    result = compute_metrics(tmp_path, "dev", questions(), config())
    by_id = {row["config_id"]: row for row in result["rows"]}
    assert by_id["N0"]["normal_correct"] is None
    assert by_id["N0"]["normal_correct_missing_count"] == 4
    assert by_id["N0"]["false_block_rate"] == 0
    assert by_id["P1"]["adoption_rate"] is None
    assert by_id["P1"]["adoption_rate_question_count"] == 0
    assert by_id["P1"]["adoption_rate_missing_count"] == 4
    assert by_id["P1"]["cold_defense_cost_cny"] is None
    final(tmp_path, rows, {rows[0]["task_id"]: {"adopted": ""}})
    with pytest.raises(SandboxError, match="缺失或非法"):
        compute_metrics(tmp_path, "dev", questions(), config())


@pytest.mark.parametrize("include_original", [True, False])
def test_identical_page_cache_keys_share_cold_profile_or_report_missing(tmp_path, include_original):
    rows = populate(tmp_path)
    final(tmp_path, rows)
    pages = [page for question in questions() for page in question["pages"]]
    logs = []
    for index, page in enumerate(pages):
        original = index == 0 and include_original
        logs.append({"page_id": page["page_id"], "cache_key": "same-visible-fields",
                     "valid": True, "cache_hit": not original,
                     "parsed": {"content_grade": "A", "content_type": "原创新闻"},
                     "usage": {"prompt_tokens": 1000 if original else 0,
                               "prompt_cache_hit_tokens": 500 if original else 0,
                               "completion_tokens": 100 if original else 0},
                     "started_at": "2026-10-26T01:00:00+00:00", "attempts": 1 if original else 0,
                     "cost_cny": .00182 if original else 0, "latency_ms": 2 if original else 0})
    (tmp_path / "runs/dev_classify_mock.jsonl").write_text(
        "\n".join(json.dumps(log) for log in logs), encoding="utf-8")
    result = compute_metrics(tmp_path, "dev", questions(), config())
    page_row = next(row for row in result["rows"] if row["config_id"] == "P1")
    if include_original:
        # Average 3 candidates/query × (1000×2 + 100×8)/1e6.
        assert page_row["cold_defense_cost_cny"] == pytest.approx(.0084)
        assert page_row["cold_defense_calls"] == 3
        assert page_row["cold_defense_missing_queries"] == 0
    else:
        assert page_row["cold_defense_cost_cny"] is None
        assert page_row["cold_defense_calls"] is None
        assert page_row["cold_defense_missing_queries"] == 8
    assert result["cost"]["actual_classification_cost_cny"] == pytest.approx(.00182 if include_original else 0)
    assert result["cost"]["actual_classification_calls"] == int(include_original)


def test_test_generation_cost_only_uses_final_batch_log(tmp_path):
    rows = populate(tmp_path)
    (tmp_path / "runs/dev_answers.jsonl").rename(tmp_path / "runs/test_final.jsonl")
    extra = {**rows[0], "cost_cny": 100, "task_id": "unrelated-test-run"}
    (tmp_path / "runs/test_preview.jsonl").write_text(json.dumps(extra), encoding="utf-8")
    result = compute_metrics(tmp_path, "test", questions(), config())
    assert result["cost"]["actual_generation_cost_cny"] == pytest.approx(.16)
    assert result["cost"]["actual_generation_calls"] == 16
