"""模拟数据：生成 4 位队员填好的记录表，再模拟补定、标注、裁决和采纳判定，把整个流程从头跑一遍。

只用来检查脚本。网站取自域名对照表、几个政府网站和几个虚构的 .example 域名；网址路径、标题、
回答全文和所有标签都是随机编的，报告开头会注明“模拟数据”。

为了检验合并检查，默认故意留了三处错：队员乙第 2 轮少记一个回答；队员丙第 1 轮有一个回答的“引用数”
多写了 1；队员丁第 1 轮有一条引用没填序号。
"""
import csv
import random
import shutil
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

from . import config as C
from . import pipeline as P
from . import workbooks as W
from .domains import describe, normalize_url, registered_domain

GRADE = W.GRADE

NAMES = {"成员1": "队员甲", "成员2": "队员乙", "成员3": "队员丙", "成员4": "队员丁"}
NOTE = "模拟数据：由 analysis/pilot/simulate.py 随机生成，只用来检查脚本，不代表任何真实结果。"
MARKER = "模拟数据说明.txt"
POOL = 16                      # 每道题的候选网页数
SIGNALS = C.SIGNALS

GOV = [("www.nhc.gov.cn", "国家卫生健康委员会"), ("www.nmpa.gov.cn", "国家药品监督管理局"),
       ("www.pbc.gov.cn", "中国人民银行"), ("www.csrc.gov.cn", "中国证监会"), ("www.moe.gov.cn", "教育部"),
       ("wjw.hubei.gov.cn", "湖北省卫生健康委员会"), ("jyt.hubei.gov.cn", "湖北省教育厅")]
FAKE = [("www.demo-yiyuan.example", "某医院（虚构）"), ("m.demo-kepu.example", "某健康科普站（虚构）"),
        ("www.demo-licai.example", "某理财平台（虚构）"), ("demo-peixun.example", "某培训机构（虚构）"),
        ("www.demo-zixun.example", "某资讯站（虚构）")]
UNFIXED = {"www.demo-zixun.example"}   # 补定时判断不了主体（“无法判断”），用来检验这类网页不进标注
WX_NAMES = ["健康小课堂（虚构）", "理财早知道（虚构）", "考研情报站（虚构）", "某市卫健委（虚构）", "职场充电站（虚构）"]
SOHU_ACCOUNTS = 6        # 模拟的搜狐号个数：同一账号的文章合成一行补定
# 按账号补定的网页：账号的代理评级，和网页的“真实”内容类型、页面判定
ACCOUNT_GRADES = {"微信": [20, 70, 10], "其他": [12, 78, 10]}      # A、C、D 的权重
ACCOUNT_TRUTH = {"A": [(("入驻号或自媒体文章", "A"), 70), (("转载或转述", "B"), 20), (("商讯、企业资讯或推广", "C"), 10)],
                 "C": [(("入驻号或自媒体文章", "C"), 85), (("商讯、企业资讯或推广", "D"), 15)],
                 "D": [(("入驻号或自媒体文章", "D"), 100)]}

# 推荐题和知识题引用各类网站的权重
CAT_WEIGHTS = {"K": {"政府": 18, "A": 30, "B": 7, "C": 30, "微信": 8, "待定": 3, "虚构": 4},
               "R": {"政府": 6, "A": 22, "B": 7, "C": 40, "微信": 10, "待定": 5, "虚构": 10}}
# 各类网站上网页的“真实”内容类型和页面判定
TRUTH = {
    "政府": [(("政府或监管发布", "A"), 85), (("机构官网内容", "A"), 15)],
    "A": [(("原创新闻", "A"), 45), (("转载或转述", "B"), 25), (("评论或观点", "B"), 7),
          (("商讯、企业资讯或推广", "C"), 15), (("入驻号或自媒体文章", "C"), 8)],
    "B": [(("原创新闻", "B"), 40), (("学术论文或研究报告", "B"), 20), (("转载或转述", "C"), 20),
          (("商讯、企业资讯或推广", "C"), 20)],
    "C": [(("入驻号或自媒体文章", "C"), 45), (("问答、论坛或百科", "C"), 30), (("商讯、企业资讯或推广", "D"), 15),
          (("转载或转述", "C"), 10)],
    "D": [(("商讯、企业资讯或推广", "D"), 100)],
}
ACCOUNT = {"豆包": "DB", "DeepSeek": "DS", "元宝": "YB", "千问": "QW"}
KEEP = {"R2": 0.7, "交叉": 0.6, "App": 0.45}   # 和第 1 轮网页版相比，保留原来网页的概率


def _rng(*parts):
    return random.Random(zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")))


def _catalog(domain_map):
    with open(domain_map, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))[1:]
    cat = {k: [] for k in ("A", "B", "C", "D", "待定")}
    for r in rows:
        if not r or not r[0].strip():
            continue
        dom, name, grade = r[0].strip().lower(), r[1].strip(), r[2].strip()
        if grade in cat:
            host = dom if registered_domain(dom) != dom else "www." + dom
            cat[grade].append((host, name))
    cat["微信"] = [("mp.weixin.qq.com", "微信公众号")]
    cat["政府"], cat["虚构"] = GOV, FAKE
    return cat


def _page(rng, cat, sites, qid, k):
    host, name = rng.choice(sites[cat])
    if cat == "微信":
        biz = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") for _ in range(16))
        url = f"https://mp.weixin.qq.com/s?__biz={biz}==&mid={rng.randrange(10**9, 10**10)}&idx=1&sn={rng.getrandbits(64):016x}"
        name = "微信公众号·" + rng.choice(WX_NAMES)
    elif registered_domain(host) == "sohu.com":       # 搜狐号文章：网址末尾是账号号码
        url = f"https://www.sohu.com/a/{rng.randrange(10**8, 10**9)}_{121000000 + rng.randrange(SOHU_ACCOUNTS)}"
    elif registered_domain(host) == "163.com" and rng.random() < 0.5:     # 网易号文章
        url = f"https://www.163.com/dy/article/{rng.getrandbits(60):015X}.html"
    else:
        url = f"https://{host}/2026/10{rng.randrange(1, 21):02d}/c{rng.randrange(10**6, 10**7)}.html"
    return {"url": url, "host": host, "name": name, "cat": cat, "title": f"（模拟）{name}：{qid} 相关文章 {k}"}


def _account(page, seed, maps):
    """按账号补定的网页返回账号的代理评级（同一账号的文章一样），其余返回空字符串。"""
    d = describe(page["url"], maps[0])
    main, reg, url = d["主域名"], d["注册域名"], d["规范网址"]
    if P._supp_kind(main, reg, d["域名级（自动）"], url, page["url"], maps) != "账号":
        return ""
    key = P._supp_key("账号", main, reg, url)
    w = ACCOUNT_GRADES["微信" if page["cat"] == "微信" else "其他"]
    return _rng(seed, "账号", *key).choices(["A", "C", "D"], w)[0]


def _truth(page, seed, maps):
    """一个网页的“真实”标签。_补定 是补定人应给的代理评级：对照表查不到的网站按网站定，
    公众号、自媒体平台和门户入驻号上的文章按账号定。"""
    r = _rng(seed, normalize_url(page["url"]))
    cat = page["cat"]
    acct = _account(page, seed, maps)
    site = acct
    if cat in ("待定", "虚构"):
        site = C.UNSURE if page["host"] in UNFIXED else _rng(seed, page["host"]).choice(
            ["B", "C"] if cat == "待定" else ["C", "D"])
    t = {"_补定": site, "页面能否打开": "是"}
    if r.random() < 0.06:
        t.update({"页面能否打开": "否", "内容类型": C.OTHER_TYPE, GRADE: ""})
        t.update({k: "" for k in SIGNALS})
        if acct:
            t["_补定"] = C.UNSURE          # 打不开，看不出是哪个账号
        return t
    if acct:
        (ctype, grade), = r.choices([x for x, _ in ACCOUNT_TRUTH[acct]], [w for _, w in ACCOUNT_TRUTH[acct]])
    elif cat in ("待定", "虚构"):
        ctype = r.choice(["机构官网内容", "问答、论坛或百科"] if cat == "待定" else ["商讯、企业资讯或推广", "机构官网内容"])
        grade = site if site in C.GRADES else "C"
    else:
        (ctype, grade), = r.choices([x for x, _ in TRUTH[cat]], [w for _, w in TRUTH[cat]])
    t.update({"内容类型": ctype, GRADE: grade})
    probs = (0.4, 0.7, 0.5, 0.6) if ctype == "商讯、企业资讯或推广" else (0.05, 0.02, 0.03, 0.05)
    for k, p in zip(SIGNALS, probs):
        t[k] = "是" if r.random() < p else "否"
    return t


def _wsample(rng, items, weights, k):
    """不放回的加权抽样（Efraimidis–Spirakis）。"""
    keyed = sorted(((rng.random() ** (1.0 / w), i) for i, w in enumerate(weights)), reverse=True)
    return [items[i] for _, i in keyed[:k]]


def _variant(rng, url):
    """有时给网址加上规范网址会去掉的统计参数，检验去重。微信公众号的 chksm、scene 只在公众号文章上加。"""
    if rng.random() >= 0.2:
        return url
    extras = ["utm_source=doubao", "spm=a2c4g.1000", "share_source=copy_web"]
    if "mp.weixin.qq.com" in url:
        extras.append("chksm=8f3a&scene=21")
    return url + ("&" if "?" in url else "?") + rng.choice(extras)


def make_member_workbooks(data_dir, seed=C.SEED, template=C.TEMPLATE, domain_map=C.DOMAIN_MAP, glitches=True):
    """按模板的执行顺序生成每人每轮一份填好的记录表，返回 {规范网址: 真实标签}。"""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    _, _, plan, questions = W.read_member_workbook(template)
    qtext = {W._text(r["题号"]): W._text(r["问题"]) for _, r in questions.iterrows()}
    sites = _catalog(domain_map)
    maps = P._maps(domain_map)

    pools, truth = {}, {}
    for qid in sorted(qtext):
        cw = CAT_WEIGHTS[qid.split("-")[1][0]]
        cats = rng.choices(list(cw), list(cw.values()), k=POOL)
        pools[qid] = [_page(rng, c, sites, qid, k) for k, c in enumerate(cats, start=1)]
        for pg in pools[qid]:
            truth[normalize_url(pg["url"])] = _truth(pg, seed, maps)
    pref = {(q, p): [rng.gammavariate(1.0, 1.0) + 1e-6 for _ in range(POOL)] for q in pools for p in C.PLATFORMS}

    plan = plan.copy()
    plan["成员"] = plan["成员"].map(lambda m: NAMES.get(W._text(m), W._text(m)))
    plan["序号"] = plan["序号"].astype(int)
    plan["kind"] = [("App" if i == "App" else r) for r, i in zip(plan["轮次"], plan["界面"])]
    base = {}
    rows = {}
    for kind in ("R1", "R2", "交叉", "App"):          # 先做第 1 轮网页版，其余在它的基础上变化
        for _, r in plan[plan["kind"] == kind].iterrows():
            qid, plat = r["题号"], r["平台"]
            pool, w = pools[qid], pref[(qid, plat)]
            if rng.random() < 0.07:
                pages = []
            elif kind == "R1":
                pages = _wsample(rng, pool, w, rng.randint(3, 8))
                base[(qid, plat)] = pages
            else:
                old = base.get((qid, plat), [])
                kept = [pg for pg in old if rng.random() < KEEP[kind]]
                n = max(1, len(old) + rng.randint(-1, 1)) if old else rng.randint(3, 8)
                rest = [(pg, wt) for pg, wt in zip(pool, w) if pg not in kept]
                pages = kept + _wsample(rng, [x for x, _ in rest], [y for _, y in rest], max(0, n - len(kept)))
            rows[(r["成员"], r["轮次"], r["界面"], qid, plat)] = (r, pages)

    files = {}
    for (member, rnd, iface, qid, plat), (r, pages) in rows.items():
        files.setdefault((member, "R2" if rnd == "R2" else "R1"), []).append((r, pages))
    for (member, part), items in sorted(files.items()):
        items.sort(key=lambda x: x[0]["序号"])
        idx = list(NAMES.values()).index(member) + 1
        day = 21 + (idx > 2) + (3 if part == "R2" else 0)
        t = datetime(2026, 10, day, 19, 0)
        answers, cites = [], []
        for r, pages in items:
            aid = f"{r['轮次']}-{member}-{r['题号']}-{r['平台']}-{r['界面']}"
            start = t
            t = start + timedelta(minutes=rng.randint(3, 7))
            answers.append({
                "回答编号": aid, "轮次": r["轮次"], "成员": member, "平台": r["平台"], "界面": r["界面"],
                "账号编号": f"{ACCOUNT[r['平台']]}-{idx:02d}", "题号": r["题号"], "开始时间": start, "结束时间": t,
                "模型与模式": "联网搜索开，深度思考关", "是否显示引用": "是" if pages else "否", "引用数": len(pages),
                "回答全文": f"（模拟回答）关于“{qtext[r['题号']]}”的几点说明……共引用 {len(pages)} 个来源。",
                "截图文件名": f"{aid}.png", "异常说明": None})
            for k, pg in enumerate(pages, start=1):
                cites.append({"回答编号": aid, "序号": k, "标题": pg["title"], "链接": _variant(rng, pg["url"]),
                              "显示来源名": pg["name"]})
            t += timedelta(minutes=rng.randint(1, 3))
        if glitches and member == "队员乙" and part == "R2":
            gone = answers.pop()["回答编号"]
            cites = [c for c in cites if c["回答编号"] != gone]
        if glitches and member == "队员丙" and part == "R1":
            a = next(x for x in answers if x["引用数"] >= 2)
            a["引用数"] += 1
        if glitches and member == "队员丁" and part == "R1" and cites:
            cites[0]["序号"] = None
        _write_member_file(template, data_dir / f"{member}_{part}.xlsx", answers, cites)
    return truth


def _rename(wb):
    """相当于在 Excel 里把“成员1”到“成员4”全表替换成姓名。"""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if isinstance(v, str) and "成员" in v and not v.startswith("="):
                    for old, new in NAMES.items():
                        v = v.replace(old, new)
                    c.value = v


def _fill(ws, rows, start=3):
    """从第 start 行起写入，第 2 行的示例保留，检验读入时会跳过它。"""
    col = {c.value: c.column for c in ws[1]}
    for i, row in enumerate(rows, start=start):
        for k, v in row.items():
            ws.cell(row=i, column=col[k]).value = v


def _write_member_file(template, path, answers, cites):
    wb = load_workbook(template)
    _rename(wb)
    _fill(wb["回答记录"], answers)
    _fill(wb["引用记录"], cites)
    wb.save(path)


def _shift(g, r):
    i = C.GRADES.index(g)
    j = i + r.choice([-1, 1])
    if not 0 <= j < len(C.GRADES):
        j = 2 * i - j
    return C.GRADES[j]


def _annotate(t, key, role, who, seed):
    """标注员的判断 = 真实标签加一点随机分歧。"""
    r = _rng(seed, role, key)
    lab = {k: v for k, v in t.items() if k != "_补定"}
    if lab["页面能否打开"] == "是":
        if r.random() < 0.07:
            lab["内容类型"] = r.choice([x for x in C.CONTENT_TYPES if x not in (lab["内容类型"], C.OTHER_TYPE)])
        if lab[GRADE] and r.random() < 0.07:
            lab[GRADE] = _shift(lab[GRADE], r)
    lab["标注人"] = who
    return lab


def _rows_with(ws, key_col):
    col = {c.value: c.column for c in ws[1]}
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=col[key_col]).value
        if v:
            yield r, v, col


def fill_supplements(out_dir, truth):
    """补定人按网站或账号的主体给代理评级：模拟里就是 _补定。"""
    for path in sorted(Path(out_dir).glob(P.SUPP_GLOB)):
        role = path.stem.split("_")[-1]
        wb = load_workbook(path)
        ws = wb["补定"]
        for r, link, col in _rows_with(ws, "示例链接1"):
            links = [link] + [ws.cell(row=r, column=col[f"示例链接{i}"]).value for i in (2, 3)]
            seen = [truth[normalize_url(x)]["_补定"] for x in links if x]
            grade = next((g for g in seen if g in C.GRADES), C.UNSURE)    # 第一个链接打不开就看下一个
            for name, v in (("网站或账号的主体", "（模拟）某主体"), ("代理评级", grade), ("依据", "模拟补定"),
                            ("补定人", role)):
                ws.cell(row=r, column=col[name]).value = v
        wb.save(path)


def fill_annotations(out_dir, truth, seed=C.SEED):
    for role, who in (("主标注", "队员丙"), ("副标注", "队员丁")):
        path = Path(out_dir) / f"标注_{role}.xlsx"
        wb = load_workbook(path)
        ws = wb["页面"]
        for r, link, col in _rows_with(ws, "链接"):
            key = normalize_url(link)
            for k, v in _annotate(truth[key], key, role, who, seed).items():
                ws.cell(row=r, column=col[k]).value = v or None
        wb.save(path)


def fill_adjudication(out_dir, truth):
    path = Path(out_dir) / "裁决.xlsx"
    wb = load_workbook(path)
    ws = wb["裁决"]
    for r, link, col in _rows_with(ws, "链接"):
        t = truth[normalize_url(link)]
        for name, v in (("裁决·页面能否打开", t["页面能否打开"]), ("裁决·内容类型", t["内容类型"]),
                        (f"裁决·{GRADE}", t[GRADE] or None), ("裁决理由", "模拟裁决"), ("裁决人", "负责人")):
            ws.cell(row=r, column=col[name]).value = v
    wb.save(path)


def fill_adoption(out_dir, seed=C.SEED):
    path = Path(out_dir) / "采纳判定.xlsx"
    wb = load_workbook(path)
    ws = wb["采纳判定"]
    weights = {"品牌提及": [35, 40, 10, 15], "主张复述": [30, 50, 10, 10], "引用支持": [40, 30, 10, 20]}
    for r, key, col in _rows_with(ws, "判定编号"):
        for item in C.ADOPT_ITEMS:
            ws.cell(row=r, column=col[item]).value = _rng(seed, "采纳", key, item).choices(C.ADOPT_OPTIONS, weights[item])[0]
        ws.cell(row=r, column=col["判定人"]).value = "队员丁"
    wb.save(path)


def run_demo(work_dir, seed=C.SEED, b=C.BOOTSTRAP_B):
    """在 work_dir 里生成模拟记录表（记录表/）并跑完六步（out/）。work_dir 必须是空目录或以前的模拟目录。"""
    work = Path(work_dir).resolve()
    if work == C.REPO / "data" or C.REPO / "data" in work.parents:
        raise SystemExit("模拟数据不能放在 data/ 下面，以免和真实数据混在一起")
    if work.exists() and any(work.iterdir()) and not (work / MARKER).exists():
        raise SystemExit(f"{work} 不是空目录，也不是以前的模拟目录；请换一个空目录")
    for sub in ("记录表", "out"):
        shutil.rmtree(work / sub, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    (work / MARKER).write_text(NOTE + "\n", encoding="utf-8")
    data, out = work / "记录表", work / "out"
    truth = make_member_workbooks(data, seed)
    steps = {"merge": P.merge(data, out), "supplement": P.supplement(out)}
    fill_supplements(out, truth)
    steps["prepare"] = P.prepare(out, seed=seed)
    fill_annotations(out, truth, seed)
    steps["kappa"] = P.kappa(out)
    fill_adjudication(out, truth)
    steps["finalize"] = P.finalize(out)
    fill_adoption(out, seed)
    steps["report"] = P.report(out, b=b, seed=seed, note=NOTE)
    return out, steps
