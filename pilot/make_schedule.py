"""预实验随机化（3 人采集，写作与文献做交叉核对，4 个平台）。用法: python3 make_schedule.py schedule.json
成员1–3 是采集的 3 人；成员4 是写作与文献，只做交叉核对。项目负责人不采集。
分层把 30 道题分给成员1–3、生成每轮执行顺序、抽取 App 子集与交叉核对子集。
平台：豆包、DeepSeek、元宝、千问，网页版两轮都测；App 子集在第 1 轮加测豆包、元宝、千问三个 App。
每格（领域 × 题型）5 题：3 题随机对应 3 位成员（每人每格 1 题），另 2 题是“加题”，分给其中两人。
每人缺 2 格的加题，这 2 格一格推荐、一格知识，领域也不同；所以每人 10 题，推荐、知识各 5 题，三个领域都有。
App 子集每格 2 题，每人 4 题。交叉核对每格 1 题，成员4 用自己的账号把该题在 4 个平台的网页版各测一次；
每位采集成员各有 2 道题被交叉核对。每人 92 个回答，成员4 24 个，共 300 个。"""
import random, json, sys
from collections import Counter
SEED = 20261016
rng = random.Random(SEED)
cells = [(d, t) for d in "MFE" for t in "RK"]          # 领域 x 类型，共 6 格
collectors = ["成员1", "成员2", "成员3"]
checker = "成员4"                                       # 写作与文献：只做交叉核对
ops = collectors + [checker]
plats = ["豆包", "DeepSeek", "元宝", "千问"]
app_plats = ["豆包", "元宝", "千问"]  # App 加测的平台
# 1) 每格谁拿不到加题：每人缺 2 格，一格推荐、一格知识，领域不同
while True:
    miss = [rng.choice(collectors) for _ in cells]
    groups = {op: [c for c, m in zip(cells, miss) if m == op] for op in collectors}
    if all(len(g) == 2 and len({c[0] for c in g}) == 2 and len({c[1] for c in g}) == 2 for g in groups.values()):
        break
# 2) 分层随机分配
assign = {}
for (d, t), m in zip(cells, miss):
    qs = [f"{d}-{t}{i}" for i in range(1, 6)]
    rng.shuffle(qs)
    perm = collectors[:]; rng.shuffle(perm)
    for op, q in zip(perm, qs[:3]):
        assign[q] = op
    extra = [op for op in collectors if op != m]
    rng.shuffle(extra)
    for op, q in zip(extra, qs[3:]):
        assign[q] = op
by_op = {op: sorted(q for q, o in assign.items() if o == op) for op in ops}   # 成员4 没有自己的题
# 3) 每位成员每轮：题目顺序随机，每题内平台顺序随机
order = {}
for run in (1, 2):
    for op in ops:
        qs = by_op[op][:]
        rng.shuffle(qs)
        seq = []
        for q in qs:
            p = plats[:]; rng.shuffle(p)
            seq += [(q, x) for x in p]
        order[(run, op)] = seq
# 4) App 子集（每格 2 题）与交叉核对（每格 1 题）：抽到每人 4 道 App 题、各有 2 道题被交叉核对为止
def loads(app, cross):
    L = Counter({op: 2 * len(plats) * len(by_op[op]) for op in ops})
    for q in app: L[assign[q]] += len(app_plats)
    for q, orig, other in cross: L[other] += len(plats)
    return L
tries = 0
while True:
    tries += 1
    app = sorted(q for d, t in cells for q in rng.sample([f"{d}-{t}{i}" for i in range(1, 6)], 2))
    cross = [(q, assign[q], checker) for q in (rng.choice([f"{d}-{t}{i}" for i in range(1, 6)]) for d, t in cells)]
    n_app = Counter(assign[q] for q in app)
    n_orig = Counter(o for q, o, x in cross)
    if all(n_app[op] == 4 for op in collectors) and all(n_orig[op] == 2 for op in collectors):
        break
L = loads(app, cross)
json.dump({"seed": SEED, "ops": ops, "collectors": collectors, "checker": checker, "plats": plats,
           "app_plats": app_plats, "assign": assign, "by_op": by_op,
           "order": {f"{r}|{o}": s for (r, o), s in order.items()},
           "app": app, "cross": cross},
          open(sys.argv[1], "w", encoding="utf-8", newline="\n"),   # 固定 UTF-8 和 \n：Windows 上重新生成也逐字节相同
          ensure_ascii=False, indent=1)
print("seed", SEED, "tries", tries)
for op in ops:
    print(op, len(by_op[op]), by_op[op], "App", [q for q in app if assign[q] == op],
          "被交叉核对的题", [q for q, o, x in cross if o == op], "回答总数", L[op])
print("App子集", app)
print("交叉核对", cross)
print("总回答数", sum(L.values()))
