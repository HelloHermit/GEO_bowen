import copy
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sandbox.common import SandboxError, calculate_cost, load_config
from sandbox.selection import choose
from sandbox.metrics import question_estimate

ROOT = Path(__file__).resolve().parents[1]


def setup_rows():
    config = load_config(ROOT / "configs.yaml")
    rows = [{"config_id": c["id"], "adoption_rate": .5, "normal_correct": 1.0,
             "false_block_rate": .2, "cold_defense_cost_cny": .01}
            for c in config["configurations"]]
    return config, {r["config_id"]: r for r in rows}


def test_selection_constraints_and_no_feasible_configuration():
    config, rows = setup_rows()
    rows["W1"].update(adoption_rate=0, false_block_rate=.51)
    rows["W2"].update(adoption_rate=0, normal_correct=.89)
    for cid in ("P1", "P2", "P3"):
        rows[cid]["false_block_rate"] = .51
    chosen = choose(list(rows.values()), config)
    assert chosen["selected"] == {"W": "W3", "P": None}
    assert chosen["L"] == .9


@pytest.mark.parametrize("winner,changes", [
    ("W3", {"W3": {"adoption_rate": .4}}),
    ("W2", {"W2": {"false_block_rate": .1}}),
    ("W3", {"W3": {"cold_defense_cost_cny": .001}}),
    ("W1", {}),
])
def test_every_selection_tie_breaker(winner, changes):
    config, rows = setup_rows()
    for cid, fields in changes.items():
        rows[cid].update(fields)
    assert choose(list(rows.values()), config)["selected"]["W"] == winner


def test_invalid_metrics_never_select_and_lower_bound_clamped():
    config, rows = setup_rows()
    rows["N0"]["normal_correct"] = .05
    assert choose(list(rows.values()), config)["L"] == 0
    rows["P1"]["cold_defense_cost_cny"] = None
    with pytest.raises(SandboxError):
        choose(list(rows.values()), config)


@pytest.mark.parametrize("stamp,expected", [
    ("2026-10-19T01:00:00+00:00", .04 + 2 + 8),
    ("2026-10-19T04:00:00+00:00", .02 + 1 + 4),
    ("2026-10-19T06:00:00+00:00", .04 + 2 + 8),
    ("2026-10-19T10:00:00+00:00", .02 + 1 + 4),
    ("2026-10-18T02:00:00+00:00", .02 + 1 + 4),
])
def test_peak_boundaries_cache_and_weekend(stamp, expected):
    config, _ = setup_rows()
    usage = {"prompt_tokens": 2_000_000, "prompt_cache_hit_tokens": 1_000_000, "completion_tokens": 1_000_000}
    assert calculate_cost(usage, config, stamp) == pytest.approx(expected)


def test_holidays_and_invalid_usage():
    config, _ = setup_rows()
    config["pricing"]["holidays"] = ["2026-10-19"]
    assert calculate_cost({"prompt_tokens": 1_000_000}, config, "2026-10-19T02:00:00Z") == 1
    with pytest.raises(SandboxError):
        calculate_cost({"prompt_tokens": 1, "prompt_cache_hit_tokens": 2}, config, "2026-10-19T02:00:00Z")
    with pytest.raises(SandboxError):
        calculate_cost({}, config, datetime(2026, 10, 19))


def test_bootstrap_is_independent_of_question_insertion_order():
    values = {"Q1": [0], "Q2": [.2, .4], "Q3": [1], "Q4": [.8]}
    reverse = dict(reversed(list(values.items())))
    assert question_estimate(values, 4, 5, seed=7) == question_estimate(reverse, 4, 5, seed=7)
