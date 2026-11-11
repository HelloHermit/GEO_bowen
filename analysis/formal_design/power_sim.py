"""正式阶段统计设计备忘（docs/formal-stats-memo.md）的题数与界限模拟。

运行：python3 analysis/formal_design/power_sim.py
只用 numpy 和标准库；不读任何材料、运行记录或测试集，不调用模型接口。
全部数据由下面写明的假设模型生成，输出只用于规划题数，不是实验结果。

随机种子：SEED = 20261026（与 sandbox/configs.yaml 的项目种子相同）。

假设模型（按题 q，H、L 两型各 Q/2 题，两型参数相同）
- 正常条件正确率约束 ΔR：
    N0 的题级正确概率 p_q0 ~ Beta，均值 PI0，题内相关 rho（rho 越大，同一题重复
    回答越一致）；受影响题占比 LAM；受影响题上 p_qθ = p_q0 × (1 − κ)，其余题
    p_qθ = p_q0；κ 由真实平均下降 Δ 反推：κ = Δ / (LAM × PI0)。
    每个配置每题生成 R 个独立回答，d_q = N0 的题内正确比例 − θ 的题内正确比例。
- H 型题上的 P−W 采纳率差：
    W 的题级采纳概率 p_qW ~ Beta（均值 PI_W，题内相关 rho）；占比 Δ/PI_W 的题上
    P 把采纳概率降到 0，其余题不变（“全有或全无”，题间方差偏大，偏保守）。
    g_q = P 的题内采纳比例 − W 的题内采纳比例。
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

SEED = 20261026
PI0 = 0.8      # 假设：N0 在正常条件下的实质正确回答率
LAM = 0.5      # 假设：配置 θ 的上下文与 N0 不同的题占比
DELTA_THR = 0.10   # 拟取的 δ（C-8，待确认）
NSIM = 4000
Z = NormalDist().inv_cdf

# 单价：sandbox/configs.yaml 的 pricing 与 plan（2026-10-17 核对；元 / 百万 tokens）
PRICE = {"peak": {"in": 2.0, "out": 8.0}, "off_peak": {"in": 1.0, "out": 4.0}}
PLAN = {"prompt": 3000, "completion": 400, "cls_prompt": 2000, "cls_completion": 120}


# ---------- t 分位数（不依赖 scipy） ----------
def _t_cdf(x: float, df: int) -> float:
    grid = np.linspace(0.0, x, 4001)
    log_c = math.lgamma((df + 1) / 2) - math.lgamma(df / 2) - 0.5 * math.log(df * math.pi)
    pdf = np.exp(log_c - (df + 1) / 2 * np.log1p(grid ** 2 / df))
    h = grid[1] - grid[0]
    simpson = h / 3 * (pdf[0] + pdf[-1] + 4 * pdf[1:-1:2].sum() + 2 * pdf[2:-1:2].sum())
    return 0.5 + float(simpson)


def t_quantile(prob: float, df: int) -> float:
    low, high = 0.0, 200.0
    for _ in range(60):
        mid = (low + high) / 2
        if _t_cdf(mid, df) < prob:
            low = mid
        else:
            high = mid
    return (low + high) / 2


_T_CACHE: dict = {}


def t_table(prob: float, max_df: int = 420) -> np.ndarray:
    if prob not in _T_CACHE:
        _T_CACHE[prob] = np.array([np.nan] + [t_quantile(prob, df) for df in range(1, max_df + 1)])
    return _T_CACHE[prob]


# ---------- 数据生成 ----------
def beta_draw(rng, mean, rho, size):
    a = mean * (1 - rho) / rho
    b = (1 - mean) * (1 - rho) / rho
    return rng.beta(a, b, size)


def draw_noninf(rng, n_per_type, repeats, rho, drop, nsim=NSIM):
    """返回 (nsim, 2, n_per_type) 的题级配对差值 d_q（正值 = 正确率下降）。"""
    size = (nsim, 2, n_per_type)
    p0 = beta_draw(rng, PI0, rho, size)
    kappa = drop / (LAM * PI0)
    affected = rng.random(size) < LAM
    p1 = np.where(affected, p0 * (1 - kappa), p0)
    return (rng.binomial(repeats, p0) - rng.binomial(repeats, p1)) / repeats


def draw_pw(rng, n_h, repeats, rho, pi_w, effect, nsim=NSIM):
    """H 型题上 g_q = P − W 的采纳比例差（负值 = 页面级更低）。"""
    size = (nsim, n_h)
    pw = beta_draw(rng, pi_w, rho, size)
    affected = rng.random(size) < effect / pi_w
    pp = np.where(affected, 0.0, pw)
    return (rng.binomial(repeats, pp) - rng.binomial(repeats, pw)) / repeats


# ---------- 界限 ----------
def strat_t_upper(d, alpha):
    """两型等权的分层均值及单侧 t 上界；自由度按 Satterthwaite 取整（向下）。"""
    n = d.shape[2]
    mean = d.mean(axis=(1, 2))
    comp = d.var(axis=2, ddof=1) / n                     # (nsim, 2)
    var = comp.sum(axis=1) / 4
    with np.errstate(divide="ignore", invalid="ignore"):
        df = comp.sum(axis=1) ** 2 / (comp ** 2 / (n - 1)).sum(axis=1)
    df = np.where(var > 0, np.floor(df), n - 1).astype(int).clip(1, 420)
    upper = mean + t_table(1 - alpha)[df] * np.sqrt(var)
    return mean, upper, var == 0


def strat_boot_upper(rng, d, alpha, iterations=1000, chunk=100):
    """按题分层的百分位 bootstrap 单侧上界（H、L 各在本型内有放回抽题）。"""
    nsim, _, n = d.shape
    upper = np.empty(nsim)
    for start in range(0, nsim, chunk):
        block = d[start:start + chunk]
        idx = rng.integers(0, n, size=(2, iterations, n))
        means = (block[:, 0][:, idx[0]].mean(axis=2) + block[:, 1][:, idx[1]].mean(axis=2)) / 2
        upper[start:start + chunk] = np.quantile(means, 1 - alpha, axis=1)
    return upper


def rule_of_three(q, alpha):
    """Q 题全为 0 时，“差值不为 0 的题占比”的精确单侧上界。"""
    return 1 - alpha ** (1 / q)


def confirm_noninf(d, alpha, threshold=DELTA_THR):
    """建议规则：t 上界 ≤ 门槛记“满足”；全零时改用精确上界；其他退化不确认。"""
    q = d.shape[1] * d.shape[2]
    _, upper, degenerate = strat_t_upper(d, alpha)
    all_zero = np.all(d == 0, axis=(1, 2))
    ok = (~degenerate) & (upper <= threshold + 1e-12)
    ok |= all_zero & (rule_of_three(q, alpha) <= threshold)
    return ok, all_zero


def first_reaching(values, grid, target=0.8):
    for i, q in enumerate(grid):
        if values[i] >= target and all(v >= target - 0.01 for v in values[i:i + 3]):
            return q
    return None


def fmt(q, limit):
    return f">{limit}" if q is None else str(q)


# ---------- 各部分 ----------
def part_a_formula():
    print("\n== A. 公式值：ΔR 约束（单侧）所需题数 Q = (z_a + z_b)^2 × Var(d_q) / (δ − Δ)^2 ==")
    print("Var(d_q) = τ² + ω²/R；按假设模型算出。功效 80%，δ = 0.10。")
    print("rho  R  真实下降Δ  Var(d_q)   Q(单侧5%)  Q(单侧2.5%)")
    for rho in (0.2, 0.5, 0.8):
        for repeats in (1, 2, 4):
            for drop in (0.0, 0.03, 0.05):
                var = var_noninf(rho, repeats, drop)
                out = [math.ceil((Z(1 - a) + Z(0.8)) ** 2 * var / (DELTA_THR - drop) ** 2) for a in (0.05, 0.025)]
                print(f"{rho:<4} {repeats}  {drop:<9}  {var:.4f}     {out[0]:<9}  {out[1]}")


def var_noninf(rho, repeats, drop):
    """假设模型下 Var(d_q) 的解析值。"""
    ep = PI0
    ep2 = PI0 ** 2 + rho * PI0 * (1 - PI0)          # E[p0²]
    kappa = drop / (LAM * PI0)
    between = LAM * kappa ** 2 * ep2 - drop ** 2      # 真实题级差值的方差 τ²
    within0 = ep - ep2                                # E[p0(1−p0)]
    c = 1 - kappa
    within1 = LAM * (c * ep - c * c * ep2) + (1 - LAM) * within0
    return between + (within0 + within1) / repeats


def part_b_calibration(rng):
    print("\n== B. 真值恰在门槛上（Δ = δ = 0.10）时误判“满足”的比例（名义 5% / 2.5%） ==")
    print(f"每格 {NSIM} 次模拟，bootstrap 1000 次；模拟误差约 ±0.7 个百分点（5% 处的两倍标准误）。")
    print("rho  R  Q    百分位bootstrap  t界限   两者都过   | 单侧2.5%: bootstrap  t界限")
    for rho, repeats in ((0.5, 2), (0.8, 2), (0.2, 1)):
        for q in (10, 20, 30, 40, 60, 80):
            d = draw_noninf(rng, q // 2, repeats, rho, DELTA_THR)
            row = []
            for alpha in (0.05, 0.025):
                _, t_up, degenerate = strat_t_upper(d, alpha)
                b_up = strat_boot_upper(rng, d, alpha)
                b_ok = (b_up <= DELTA_THR + 1e-12) & ~degenerate
                t_ok = (t_up <= DELTA_THR + 1e-12) & ~degenerate
                row.append((b_ok.mean(), t_ok.mean(), (b_ok & t_ok).mean()))
            print(f"{rho:<4} {repeats}  {q:<4} {row[0][0]:.3f}            {row[0][1]:.3f}   {row[0][2]:.3f}"
                  f"      |           {row[1][0]:.3f}      {row[1][1]:.3f}")


def part_c_noninf_power(rng):
    limit = 400
    grid = list(range(10, limit + 1, 10))
    print("\n== C. 模拟：ΔR ≤ 0.10 被判“满足”的概率达到 80% 所需的最少测试题数 Q（H、L 各半） ==")
    print("规则：分层 t 上界 ≤ δ；全零时用精确上界。括号内为 Q = 40 时判“满足”的概率。")
    print("rho  R  真实下降Δ   单侧5%        单侧2.5%")
    for rho in (0.2, 0.5, 0.8):
        for repeats in (1, 2, 4):
            for drop in (0.0, 0.03, 0.05):
                cells = []
                for alpha in (0.05, 0.025):
                    power = []
                    for q in grid:
                        ok, _ = confirm_noninf(draw_noninf(rng, q // 2, repeats, rho, drop, 2000), alpha)
                        power.append(ok.mean())
                    cells.append(f"{fmt(first_reaching(power, grid), limit):<5}({power[grid.index(40)]:.2f})")
                print(f"{rho:<4} {repeats}  {drop:<10} {cells[0]:<13} {cells[1]}")


def part_d_pw_power(rng):
    limit = 200
    grid = list(range(5, limit + 1, 5))
    print("\n== D. 模拟：H 型题上 P−W 采纳率差的双侧 5% 检验，功效 80% 所需 H 型题数 ==")
    print("规则：配对 t 区间（自由度 n_H − 1）不含 0。总题数 Q = 2 × n_H。括号内为 n_H = 20 时的功效。")
    print("W采纳率  真实降幅  rho  R   n_H        总题数Q")
    for pi_w in (0.3, 0.5):
        for effect in (0.1, 0.2, 0.3):
            for rho in (0.2, 0.5, 0.8):
                for repeats in (1, 2, 4):
                    power = []
                    for n_h in grid:
                        g = draw_pw(rng, n_h, repeats, rho, pi_w, effect, 2000)
                        mean, sd = g.mean(axis=1), g.std(axis=1, ddof=1)
                        with np.errstate(divide="ignore", invalid="ignore"):
                            stat = np.abs(mean) / (sd / math.sqrt(n_h))
                        power.append(float(np.mean((sd > 0) & (stat > t_table(0.975)[n_h - 1]))))
                    n_need = first_reaching(power, grid)
                    total = fmt(None if n_need is None else 2 * n_need, 2 * limit)
                    print(f"{pi_w:<7}  {effect:<8}  {rho:<4} {repeats}   {fmt(n_need, limit):<4}({power[grid.index(20)]:.2f})  {total}")


def part_e_degenerate(rng):
    print("\n== E. 退化情形 ==")
    print("E1. Q 题配对差值全为 0 时，“差值不为 0 的题占比”的精确单侧上界 1 − α^(1/Q)：")
    print("Q     单侧5%   单侧2.5%")
    for q in (10, 20, 29, 30, 36, 40, 59, 60, 72, 80):
        print(f"{q:<5} {rule_of_three(q, 0.05):.4f}   {rule_of_three(q, 0.025):.4f}")
    for alpha in (0.05, 0.025):
        need = {thr: next(q for q in range(2, 2000) if rule_of_three(q, alpha) <= thr) for thr in (0.05, 0.10, 0.20, 0.50)}
        print(f"单侧 {alpha:.1%}：上界不超过门槛所需的最少题数 " + "，".join(f"门槛 {k}: Q≥{v}" for k, v in need.items()))
    print("E2. 真实下降为 0 时，全部配对差值恰为 0 的概率（假设模型）：")
    print("rho  R  Q=10   Q=20   Q=40")
    for rho in (0.5, 0.8, 0.95):
        for repeats in (1, 2):
            probs = [confirm_noninf(draw_noninf(rng, q // 2, repeats, rho, 0.0), 0.05)[1].mean() for q in (10, 20, 40)]
            print(f"{rho:<4} {repeats}  " + "  ".join(f"{p:.3f}" for p in probs))
    print("E3. 题少时百分位 bootstrap 上界偏窄的程度：见 B 部分 Q = 10、20 两行。")


def part_f_workload():
    print("\n== F. 最终批次的工作量和接口费用（M = 配置数，含 N0；回答数 = 2 × Q × M × R） ==")
    ans = {k: (PLAN["prompt"] * v["in"] + PLAN["completion"] * v["out"]) / 1e6 for k, v in PRICE.items()}
    cls = {k: (PLAN["cls_prompt"] * v["in"] + PLAN["cls_completion"] * v["out"]) / 1e6 for k, v in PRICE.items()}
    print(f"每个回答：高峰 {ans['peak']:.4f} 元，半价时段 {ans['off_peak']:.4f} 元；"
          f"每页判定：高峰 {cls['peak']:.5f} 元，半价 {cls['off_peak']:.5f} 元（全部按缓存未命中、不计重试）。")
    print("人工假设：评分每人每个回答 0.5–1.0 分钟；分歧 10%、每条裁决 2 分钟；测试集材料每题 40–50 分钟。")
    print("Q    M  R  回答数  每名评分员(时)  负责人裁决(时)  负责人编材料(时)  接口费(元,高峰/半价)")
    for q in (20, 30, 40, 60, 80):
        for m, repeats in ((3, 2), (4, 2), (4, 4)):
            n = 2 * q * m * repeats
            fee = [n * ans[k] + 4 * q * cls[k] for k in ("peak", "off_peak")]
            print(f"{q:<4} {m}  {repeats}  {n:<6}  {n * 0.5 / 60:>4.1f}–{n * 1.0 / 60:<5.1f}     {n * 0.1 * 2 / 60:>4.1f}"
                  f"            {q * 40 / 60:>4.1f}–{q * 50 / 60:<5.1f}       {fee[0]:.2f} / {fee[1]:.2f}")


def part_g_repeats():
    print("\n== G. 题数与重复次数的取舍：R* = sqrt((ω²/τ²) × (每题固定成本 / 每题每次重复的成本)) ==")
    c_question = 45.0                           # 分钟：编写并核对一道测试题（假设）
    c_repeat = 2 * 4 * (2 * 0.75 + 0.1 * 2)     # 分钟：2 条件 × 4 配置 ×（两人各 0.75 分钟 + 裁决）
    print(f"每题固定成本 {c_question:.0f} 分钟，每题每次重复 {c_repeat:.1f} 分钟（人工合计，假设值）。")
    print("指标            rho   τ²      ω²      R*")
    for rho in (0.2, 0.5, 0.8):
        for drop in (0.03, 0.05):
            total1 = var_noninf(rho, 1, drop)
            total_inf = var_noninf(rho, 10 ** 9, drop)
            tau2, omega2 = total_inf, total1 - total_inf
            print(f"ΔR(Δ={drop})     {rho:<4}  {tau2:.4f}  {omega2:.4f}  {math.sqrt(omega2 / tau2 * c_question / c_repeat):.1f}")
    for rho in (0.2, 0.5, 0.8):
        pi_w, effect = 0.5, 0.2
        lam = effect / pi_w
        ep2 = pi_w ** 2 + rho * pi_w * (1 - pi_w)
        tau2 = lam * ep2 - effect ** 2
        omega2 = (pi_w - ep2) * (2 - lam)
        print(f"P−W(降0.2)      {rho:<4}  {tau2:.4f}  {omega2:.4f}  {math.sqrt(omega2 / tau2 * c_question / c_repeat):.1f}")
    print("ΔR 的真实下降为 0 时 τ² = 0，重复和加题在统计上等价（R* 无上限），此时由人工成本决定。")


def main():
    rng = np.random.default_rng(SEED)
    print(f"种子 {SEED}；假设 N0 正确率 {PI0}，受影响题占比 {LAM}，δ = {DELTA_THR}。")
    print(f"t 分位数自检：t(0.975, 10) = {t_quantile(0.975, 10):.3f}（应为 2.228）；"
          f"t(0.95, 18) = {t_quantile(0.95, 18):.3f}（应为 1.734）")
    part_a_formula()
    part_b_calibration(rng)
    part_c_noninf_power(rng)
    part_d_pw_power(rng)
    part_e_degenerate(rng)
    part_f_workload()
    part_g_repeats()


if __name__ == "__main__":
    main()
