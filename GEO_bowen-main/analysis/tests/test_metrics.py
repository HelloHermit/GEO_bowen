import math

import numpy as np
import pandas as pd
import pytest

from analysis.pilot import metrics as M


def test_jaccard():
    assert M.jaccard({1, 2}, {2, 3}) == pytest.approx(1 / 3)
    assert M.jaccard(set(), {1}) == 0
    assert M.jaccard(set(), set()) is None


def test_cohen_kappa():
    assert M.cohen_kappa([1, 1, 0, 0], [1, 0, 0, 0]) == pytest.approx(0.5)
    assert M.cohen_kappa(["a", "b"], ["a", "b"]) == pytest.approx(1.0)
    # 两人全标成同一类：pe = 1，κ 是 0/0，没有定义；一致率另报
    assert math.isnan(M.cohen_kappa(["a", "a"], ["a", "a"]))
    assert math.isnan(M.cohen_kappa(["A"] * 10, ["A"] * 10))
    assert M.agreement(["A"] * 10, ["A"] * 10) == 1.0
    assert math.isnan(M.cohen_kappa([], []))
    with pytest.raises(ValueError):
        M.cohen_kappa([1], [1, 2])


def test_sample_size_matches_plan_formula():
    s = M.sample_size(p=0.1, d=0.03, m=8, rho=1 / 7)
    assert s == {"n": 769, "deff": pytest.approx(2.0), "questions": 97}
    assert M.sample_size(p=0.0, d=0.03, m=8, rho=0.1) is None


def _toy(seed=1, k=30, n=8):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"题号": np.repeat([f"Q{i}" for i in range(k)], n),
                         "y": rng.integers(0, 2, size=k * n).astype(float)})


def test_bootstrap_deterministic_and_brackets_point():
    df = _toy()
    a = M.bootstrap_proportion(df, "题号", "y", b=500, seed=7)
    assert a == M.bootstrap_proportion(df, "题号", "y", b=500, seed=7)
    assert a[1] <= a[0] <= a[2]
    g = M.cluster_bootstrap(df, "题号", M.proportion("y"), b=300, seed=7)
    assert g == M.cluster_bootstrap(df, "题号", M.proportion("y"), b=300, seed=7)
    assert g[0] == pytest.approx(a[0])
    assert abs((g[2] - g[1]) - (a[2] - a[1])) < 0.05     # 两种算法的区间宽度相近


def test_bootstrap_ignores_missing():
    df = pd.DataFrame({"题号": ["a", "a", "b", "b"], "y": [1, None, 0, 0]})
    point, lo, hi = M.bootstrap_proportion(df, "题号", "y", b=200, seed=0)
    assert point == pytest.approx(1 / 3)
    assert all(math.isnan(v) for v in M.bootstrap_proportion(df.iloc[:0], "题号", "y"))


def test_icc_binary():
    clustered = pd.DataFrame({"g": list("aaaabbbbccccdddd"), "y": [1] * 4 + [0] * 4 + [1] * 4 + [0] * 4})
    assert M.icc_binary(clustered, "g", "y") == pytest.approx(1.0)
    mixed = pd.DataFrame({"g": list("aaaabbbb"), "y": [1, 0, 1, 0, 1, 0, 1, 0]})
    assert M.icc_binary(mixed, "g", "y") == 0.0
    flat = pd.DataFrame({"g": list("aabb"), "y": [0, 0, 0, 0]})          # 没有任何变异，估计不了
    assert math.isnan(M.icc_binary(flat, "g", "y"))
    assert math.isnan(M.icc_binary(clustered.iloc[:4], "g", "y"))       # 只有一组
