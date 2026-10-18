"""预实验随机化（4 人采集、4 个平台）。用法: python3 make_schedule.py schedule.json
分层把题目分给成员、生成每轮执行顺序、抽取 App 子集与交叉核对子集。
平台：豆包、DeepSeek、元宝、千问，网页版两轮都测；App 子集在第 1 轮加测豆包、元宝、千问三个 App。
交叉核对的第二人把该题在 4 个平台的网页版各测一次。
每格 5 题：4 题随机对应 4 位成员（每人每格 1 题），第 5 题为“加题”。
6 道加题：两人各 2 道、两人各 1 道，同一人的 2 道加题领域不同、题型也不同。
App 子集（每格 2 题）和交叉核对（每格 1 题）的抽取让每人的回答总数相差不超过 2（三个 App 时做不到完全相等），
每人至少做 2 道 App 加测、至少当 1 次交叉核对的第二人。"""
import random, json, sys
from collections import Counter
SEED = 20261016
rng = random.Random(SEED)
cells = [(d, t) for d in "MFE" for t in "RK"]          # 领域 x 类型，共 6 格
ops = ["成员1", "成员2", "成员3", "成员4"]
plats = ["豆包", "DeepSeek", "元宝", "千问"]
app_plats = ["豆包", "元宝", "千问"]  # App 加测的平台
# 1) 加题分给谁
while True:
    two = rng.sample(ops, 2)
    recips = two * 2 + [o for o in ops if o not in two]
    rng.shuffle(recips)
    mine = {op: [cells[i] for i, o in enumerate(recips) if o == op] for op in ops}
    if all(len({c[0] for c in v}) == len(v) and len({c[1] for c in v}) == len(v) for v in mine.values()):
        break
# 2) 分层随机分配
assign = {}
for (d, t), extra_op in zip(cells, recips):
    qs = [f"{d}-{t}{i}" for i in range(1, 6)]
    rng.shuffle(qs)
    perm = ops[:]; rng.shuffle(perm)
    for op, q in zip(perm, qs[:4]):
        assign[q] = op
    assign[qs[4]] = extra_op
by_op = {op: sorted(q for q, o in assign.items() if o == op) for op in ops}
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
# 4) App 子集与交叉核对：抽到每人总回答数相差不超过 2 为止
def loads(app, cross):
    L = Counter({op: 2 * len(plats) * len(by_op[op]) for op in ops})
    for q in app: L[assign[q]] += len(app_plats)
    for q, orig, other in cross: L[other] += len(plats)
    return L
tries = 0
while True:
    tries += 1
    app = sorted(q for d, t in cells for q in rng.sample([f"{d}-{t}{i}" for i in range(1, 6)], 2))
    cross = []
    for d, t in cells:
        q = rng.choice([f"{d}-{t}{i}" for i in range(1, 6)])
        other = rng.choice([o for o in ops if o != assign[q]])
        cross.append((q, assign[q], other))
    L = loads(app, cross)
    n_app = Counter(assign[q] for q in app)
    n_cross = Counter(x for q, o, x in cross)
    if (max(L.values()) - min(L.values()) <= 2
            and all(2 <= n_app[op] <= 4 for op in ops)
            and all(1 <= n_cross[op] <= 2 for op in ops)):
        break
json.dump({"seed": SEED, "ops": ops, "plats": plats, "app_plats": app_plats, "assign": assign, "by_op": by_op,
           "order": {f"{r}|{o}": s for (r, o), s in order.items()},
           "app": app, "cross": cross}, open(sys.argv[1], "w"), ensure_ascii=False, indent=1)
print("seed", SEED, "tries", tries)
for op in ops:
    print(op, len(by_op[op]), by_op[op], "App", [q for q in app if assign[q] == op],
          "交叉(作为第二人)", [q for q, o, x in cross if x == op], "回答总数", L[op])
print("App子集", app)
print("交叉核对", cross)
print("总回答数", sum(L.values()))
