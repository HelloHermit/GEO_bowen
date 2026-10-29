"""统计工具：Jaccard 系数、Cohen's κ、按题重抽样的置信区间、组内相关系数和样本量。"""
import math

import numpy as np
import pandas as pd


def jaccard(a, b):
    """两个集合的 Jaccard 系数；两个都为空时没有定义，返回 None。"""
    a, b = set(a), set(b)
    if not a and not b:
        return None
    return len(a & b) / len(a | b)


def cohen_kappa(x, y):
    """未加权的 Cohen's κ。x、y 是两人对同一批对象的标注，长度相同。

    两人把所有对象都标成同一类时，期望一致率 pe = 1，公式是 0/0，κ 没有定义，返回 NaN；
    这时一致率另报（用 agreement）。
    """
    x, y = list(x), list(y)
    if len(x) != len(y):
        raise ValueError("两组标注长度不同")
    n = len(x)
    if n == 0:
        return float("nan")
    cats = sorted(set(x) | set(y), key=str)
    po = sum(a == b for a, b in zip(x, y)) / n
    pe = sum((x.count(c) / n) * (y.count(c) / n) for c in cats)
    if math.isclose(pe, 1.0):
        return float("nan")
    return (po - pe) / (1 - pe)


def agreement(x, y):
    x, y = list(x), list(y)
    return sum(a == b for a, b in zip(x, y)) / len(x) if x else float("nan")


def cluster_bootstrap(df, cluster_col, stat, b=2000, seed=0, alpha=0.05):
    """按 cluster_col（通常是题号）整组重抽样，返回 stat(df) 的点估计和 95% 置信区间。

    stat 接收一个 DataFrame，返回一个数；某次重抽样算不出来（返回 None 或 NaN）时跳过。
    """
    point = stat(df)
    groups = {k: g for k, g in df.groupby(cluster_col, sort=True)}
    keys = list(groups)
    if not keys:
        return point, float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(b):
        pick = rng.choice(len(keys), size=len(keys), replace=True)
        sample = pd.concat([groups[keys[i]] for i in pick], ignore_index=True)
        v = stat(sample)
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            vals.append(v)
    if not vals:
        return point, float("nan"), float("nan")
    lo, hi = np.quantile(vals, [alpha / 2, 1 - alpha / 2])
    return point, float(lo), float(hi)


def bootstrap_proportion(df, cluster_col, flag, b=2000, seed=0, alpha=0.05, strata=None, equal=False):
    """cluster_bootstrap 的快速版，专用于“某个 0/1 列的平均值”：先按组求和、计数，再整组重抽样。

    flag 为空的行不计入；返回 (点估计, 下限, 上限)。
    strata 给出列名（或列名列表）时分层重抽样：各组按所在层归类，每层在本层的组里有放回地抽同样多个组，
    保持设计固定的各层题数（例如预实验每个“领域 × 题型”5 道题）。层取每组第一行的值。
    equal=True 时按组等权：先算每组（每道题）的比例，再对组取平均，引用多的题不占更大的分量。
    """
    cols = {"g": df[cluster_col], "y": pd.to_numeric(df[flag], errors="coerce")}
    if strata:
        names = [strata] if isinstance(strata, str) else list(strata)
        key = df[names[0]].astype(str)
        for name in names[1:]:
            key = key + "·" + df[name].astype(str)
        cols["s"] = key
    d = pd.DataFrame(cols).dropna(subset=["g", "y"])
    if d.empty:
        return float("nan"), float("nan"), float("nan")
    grp = d.groupby("g", sort=True)
    sums, counts = grp["y"].sum().to_numpy(dtype=float), grp["y"].size().to_numpy(dtype=float)
    if equal:                       # 每组算成比例、计数 1，下面的“合计 / 计数”就成了组的平均
        sums, counts = sums / counts, np.ones_like(counts)
    point = float(sums.sum() / counts.sum())
    rng = np.random.default_rng(seed)
    if not strata:
        pick = rng.integers(0, len(sums), size=(b, len(sums)))
        vals = sums[pick].sum(axis=1) / counts[pick].sum(axis=1)
    else:
        layer = grp["s"].first().to_numpy()
        tot_s, tot_c = np.zeros(b), np.zeros(b)
        for name in sorted(set(layer)):
            idx = np.flatnonzero(layer == name)
            pick = rng.integers(0, len(idx), size=(b, len(idx)))
            tot_s += sums[idx][pick].sum(axis=1)
            tot_c += counts[idx][pick].sum(axis=1)
        vals = tot_s / tot_c
    lo, hi = np.quantile(vals, [alpha / 2, 1 - alpha / 2])
    return point, float(lo), float(hi)


def wilson(k, n, z=1.96):
    """比例的 Wilson 区间，返回 (点估计, 下限, 上限)；n 为 0 时都是 NaN。用于以网页为单位的比例。"""
    if not n:
        return float("nan"), float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, max(0.0, mid - half), min(1.0, mid + half)


def proportion(flag):
    """返回一个统计函数：某个 0/1 列的平均值，没有数据时返回 NaN。"""
    def stat(d):
        s = d[flag].dropna()
        return float(s.mean()) if len(s) else float("nan")
    return stat


def icc_binary(df, cluster_col, flag):
    """0/1 变量的组内相关系数（方差分析估计），小于 0 时按 0 处理。

    少于 2 组、每组只有 1 条，或者所有取值都一样（没有任何变异）时估计不了，返回 NaN。
    """
    d = df[[cluster_col, flag]].dropna()
    g = d.groupby(cluster_col)[flag]
    n_i = g.size().to_numpy(dtype=float)
    p_i = g.mean().to_numpy(dtype=float)
    k, n = len(n_i), n_i.sum()
    if k < 2 or n <= k:
        return float("nan")
    p = d[flag].mean()
    msb = (n_i * (p_i - p) ** 2).sum() / (k - 1)
    msw = (n_i * p_i * (1 - p_i)).sum() / (n - k)
    n0 = (n - (n_i ** 2).sum() / n) / (k - 1)
    denom = msb + (n0 - 1) * msw
    if denom <= 0:
        return float("nan")
    return max(0.0, float((msb - msw) / denom))


def sample_size(p, d, m, rho, z=1.96):
    """《GEO 预实验方案》里的公式：n = z²p(1−p)/d² × DEFF，DEFF = 1 + (m−1)ρ。

    返回需要的高等级域名引用条数 n 和题数 n/m（向上取整）。p 不在 0 和 1 之间时公式不适用，返回 None；
    p 取 0 或 1 时怎么定规划值，见 pipeline._planning_p。
    """
    if not (0 < p < 1) or d <= 0 or m <= 0:
        return None
    deff = 1 + (m - 1) * max(rho, 0.0)
    n = math.ceil(z ** 2 * p * (1 - p) / d ** 2 * deff)
    return {"n": n, "deff": deff, "questions": math.ceil(n / m)}
