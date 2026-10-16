"""预实验分析的五个步骤：merge → prepare → kappa → finalize → report。

每一步读上一步的输出（都在 out_dir 里），写自己的输出。任何一步都可以重跑；
已经有人填过的标注、裁决和采纳判定不会被覆盖。改了 pilot/domain_map.csv 之后，
标注还没定稿的从 merge 重跑，已经定稿的从 finalize 重跑。
"""
import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import metrics as M
from . import workbooks as W
from .domains import auto_grade, describe, load_domain_map

PLATFORM_ALIASES = {"deepseek": "DeepSeek", "深度求索": "DeepSeek", "腾讯元宝": "元宝"}
ROUND_ORDER = {"R1": 0, "R2": 1, "交叉": 2}


# ---------- 小工具 ----------

def _platform(v):
    s = W._text(v)
    return PLATFORM_ALIASES.get(s.lower(), PLATFORM_ALIASES.get(s, s))


def parse_answer_id(aid):
    """回答编号“轮次-成员-题号-平台-界面”拆成字段；格式不对返回 None。题号本身含一个连字符。"""
    parts = W._text(aid).split("-")
    if len(parts) != 6:
        return None
    rnd, member, f, t, plat, iface = parts
    return {"轮次": rnd, "成员": member, "题号": f"{f}-{t}".upper(), "平台": _platform(plat), "界面": iface}


def qmeta(qid):
    try:
        f, t = qid.split("-")
        return C.FIELDS.get(f, ""), C.QTYPES.get(t[:1], "")
    except ValueError:
        return "", ""


def _csv(df, path):
    df.to_csv(path, index=False, encoding="utf-8-sig")


def _read(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def _nan(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def _pct(x, digits=1):
    return "—" if _nan(x) else f"{x * 100:.{digits}f}%"


def _num(x, digits=2):
    return "—" if _nan(x) else f"{x:.{digits}f}"


def _examples(items, k=20):
    items = list(items)
    shown = "、".join(str(i) for i in items[:k])
    return shown + (f" 等 {len(items)} 个" if len(items) > k else "")


def _need(path, step):
    if not Path(path).exists():
        raise SystemExit(f"找不到 {path}，请先运行 {step}")


def _issue_lines(title, items):
    return [f"## {title}", ""] + [f"- **{k}**：{_examples(v)}" for k, v in items.items()] + [""]


# ---------- 第 1 步：合并记录表 ----------

ANSWER_COLS = ["回答编号", "轮次", "成员", "平台", "界面", "账号编号", "题号", "开始时间", "结束时间", "耗时（分钟）",
               "模型与模式", "是否显示引用", "引用数", "回答全文", "截图文件名", "异常说明"]
PLAN_KEYS = ["成员", "轮次", "题号", "平台", "界面"]


def _plan_ids(p):
    p = p.copy()
    for k in PLAN_KEYS:
        p[k] = p[k].map(W._text) if k in p.columns else ""
    p["平台"] = p["平台"].map(_platform)
    p["题号"] = p["题号"].str.upper()
    p["回答编号"] = p["轮次"] + "-" + p["成员"] + "-" + p["题号"] + "-" + p["平台"] + "-" + p["界面"]
    return p


def merge(data_dir=C.DATA_DIR, out_dir=C.OUT_DIR, domain_map=C.DOMAIN_MAP):
    """读 data_dir 里所有记录表，合并成 answers.csv 和 citations.csv，并写一份检查报告。"""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    files = sorted(p for p in data_dir.glob("*.xlsx") if not p.name.startswith(("~$", "练习")))
    if not files:
        raise SystemExit(f"{data_dir} 里没有记录表（.xlsx）")
    out_dir.mkdir(parents=True, exist_ok=True)
    dmap = load_domain_map(domain_map)

    ans_parts, cit_parts, plans, questions = [], [], {}, None
    for f in files:
        a, c, p, q = W.read_member_workbook(f)
        a["来源文件"], c["来源文件"] = f.name, f.name
        ans_parts.append(a)
        cit_parts.append(c)
        if len(p):
            plans[f.name] = _plan_ids(p)
            if questions is None:
                questions = q
    answers = pd.concat(ans_parts, ignore_index=True)
    cites = pd.concat(cit_parts, ignore_index=True)
    if answers.empty:
        raise SystemExit("记录表里还没有回答")
    issues, notes = {}, {}

    # 回答表
    for k in ANSWER_COLS:
        if k not in answers.columns:
            answers[k] = None
    for k in ["回答编号", "轮次", "成员", "界面", "账号编号", "题号", "模型与模式", "是否显示引用", "回答全文",
              "截图文件名", "异常说明"]:
        answers[k] = answers[k].map(W._text)
    answers["平台"] = answers["平台"].map(_platform)
    answers["题号"] = answers["题号"].str.upper()
    no_id = answers["回答编号"] == ""
    if no_id.any():
        issues["回答没填回答编号（这几行没有用上）"] = [
            f"{r['来源文件']} 里的 {r['题号'] or '?'} {r['平台'] or '?'}" for _, r in answers[no_id].iterrows()]
        answers = answers[~no_id]

    # 同一个回答编号出现不止一次：多半是一份记录表复制成了两个文件。只用第一次出现的记录和它所在文件里的引用
    dup = answers["回答编号"].duplicated(keep="first")
    if dup.any():
        first = answers[~dup].set_index("回答编号")
        same, differ = [], []
        for _, r in answers[dup].iterrows():
            f0 = first.loc[r["回答编号"]]
            tag = f"{r['回答编号']}（{f0['来源文件']}、{r['来源文件']}）"
            (same if f0["回答全文"] == r["回答全文"] else differ).append(tag)
        if differ:
            issues["同一个回答编号记了不止一次、内容不同（只用第一次的记录，请核对）"] = differ
        if same:
            notes["同一个回答在几个文件里重复出现、内容相同（只用第一次的记录）"] = same
    answers = answers[~dup].reset_index(drop=True)
    kept = answers.set_index("回答编号")["来源文件"]

    bad_id, conflict = [], []
    for i, row in answers.iterrows():
        parsed = parse_answer_id(row["回答编号"])
        if parsed is None:
            bad_id.append(row["回答编号"])
            continue
        for k, v in parsed.items():
            if not row[k]:
                answers.at[i, k] = v
            elif row[k] != v:
                conflict.append(f"{row['回答编号']}（{k}填的是“{row[k]}”）")
    if bad_id:
        issues["回答编号格式不对"] = bad_id
    if conflict:
        issues["回答编号和所填字段对不上"] = conflict

    start, end = answers["开始时间"].map(W.parse_time), answers["结束时间"].map(W.parse_time)
    typed = pd.to_numeric(answers["耗时（分钟）"], errors="coerce")
    dur = []
    for s, e, t in zip(start, end, typed):
        if s and e and e >= s:
            dur.append(round((e - s).total_seconds() / 60, 1))
        else:
            dur.append(None if pd.isna(t) else float(t))
    answers["耗时（分钟）"] = dur
    answers["引用数"] = pd.to_numeric(answers["引用数"], errors="coerce")

    expected = set()
    if plans:
        ref = next(iter(plans))
        plan = plans[ref]
        odd = [n for n, p in plans.items() if set(p["回答编号"]) != set(plan["回答编号"])]
        if odd:
            issues[f"这几个文件的执行顺序和 {ref} 不一样（多半是成员姓名替换得不一致；核对时按 {ref}）"] = odd
        expected = set(plan["回答编号"])
        got = set(answers["回答编号"])
        missing = sorted(expected - got)
        extra = sorted(got - expected)
        if missing:
            by_member = plan[plan["回答编号"].isin(missing)].groupby("成员").size()
            issues["计划里有、但没有记录的回答"] = [f"{m} 缺 {n} 个" for m, n in by_member.items()] + missing
        if extra:
            issues["不在计划里的回答编号（多半是编号写错）"] = extra
        cols = [k for k in ["成员", "轮次", "序号", "题号", "平台", "界面", "回答编号"] if k in plan.columns]
        _csv(plan[cols], out_dir / "plan.csv")

    qtext = {}
    if questions is not None and len(questions):
        qtext = {W._text(r["题号"]).upper(): W._text(r.get("问题")) for _, r in questions.iterrows()}
    answers["领域"] = answers["题号"].map(lambda q: qmeta(q)[0])
    answers["题型"] = answers["题号"].map(lambda q: qmeta(q)[1])
    answers["问题"] = answers["题号"].map(lambda q: qtext.get(q, ""))

    bad_plat = answers[~answers["平台"].isin(C.PLATFORMS)]["回答编号"].tolist()
    if bad_plat:
        issues["平台不是豆包、DeepSeek、元宝之一"] = bad_plat
    no_flag = answers[~answers["是否显示引用"].isin(C.YES_NO)]["回答编号"].tolist()
    if no_flag:
        issues["“是否显示引用”没填或不是“是/否”"] = no_flag
    no_text = answers[answers["回答全文"] == ""]["回答编号"].tolist()
    if no_text:
        issues["回答全文为空"] = no_text

    # 引用表
    for k in ["回答编号", "序号", "标题", "链接", "显示来源名", "采集备注"]:
        if k not in cites.columns:
            cites[k] = None
    for k in ["回答编号", "标题", "链接", "显示来源名", "采集备注"]:
        cites[k] = cites[k].map(W._text)
    no_aid = cites["回答编号"] == ""
    if no_aid.any():
        issues["引用没填回答编号（这几条没有用上）"] = [
            f"{r['来源文件']}：{r['链接'] or r['标题']}" for _, r in cites[no_aid].iterrows()]
        cites = cites[~no_aid]
    cites = cites[cites["回答编号"].map(kept).fillna(cites["来源文件"]) == cites["来源文件"]].copy()
    cites["序号"] = pd.to_numeric(cites["序号"].map(W._text), errors="coerce")
    no_seq = cites["序号"].isna()
    if no_seq.any():
        top = cites.groupby("回答编号")["序号"].transform("max").fillna(0)
        cites.loc[no_seq, "序号"] = top[no_seq] + cites[no_seq].groupby("回答编号").cumcount() + 1
        issues["引用没填序号（已按行的先后补上）"] = sorted(set(cites.loc[no_seq, "回答编号"]))
    cites = cites.reset_index(drop=True)
    derived = pd.DataFrame([describe(u, dmap) for u in cites["链接"]], index=cites.index,
                           columns=["主机名", "主域名", "注册域名", "域名级（自动）", "规范网址"])
    cites = pd.concat([cites, derived], axis=1)
    cites["引用编号"] = cites["回答编号"] + "-" + cites["序号"].map(lambda v: str(int(v)))

    no_link = cites[cites["链接"] == ""]["引用编号"].tolist()
    if no_link:
        issues["引用没有链接"] = no_link
    bad_host = cites[(cites["链接"] != "") & (cites["主机名"] == "")]["引用编号"].tolist()
    if bad_host:
        issues["链接解析不出网站"] = bad_host
    orphan = cites[~cites["回答编号"].isin(set(answers["回答编号"]))]["引用编号"].tolist()
    if orphan:
        issues["引用找不到对应的回答"] = orphan
    dup_c = cites[cites.duplicated(["回答编号", "序号"], keep="first")]["引用编号"].tolist()
    if dup_c:
        issues["同一回答里序号重复（只保留第一条）"] = dup_c
    cites = cites.drop_duplicates(["回答编号", "序号"], keep="first").reset_index(drop=True)
    actual = cites.groupby("回答编号").size()
    stated = answers.set_index("回答编号")["引用数"]
    mism = [f"{aid}（写 {int(n)} 条，记了 {int(actual.get(aid, 0))} 条）"
            for aid, n in stated.items() if not pd.isna(n) and int(n) != int(actual.get(aid, 0))]
    if mism:
        issues["“引用数”和实际记录的条数不一致"] = mism
    shown_none = answers[(answers["是否显示引用"] == "是") & ~answers["回答编号"].isin(actual.index)]["回答编号"]
    if len(shown_none):
        issues["“是否显示引用”填了“是”，但没有记录引用"] = shown_none.tolist()

    meta = answers.set_index("回答编号")[["轮次", "成员", "平台", "界面", "题号", "领域", "题型"]]
    cites = cites.join(meta, on="回答编号")
    _csv(answers, out_dir / "answers.csv")
    _csv(cites, out_dir / "citations.csv")

    lines = [f"# 合并检查（{datetime.now():%Y-%m-%d %H:%M}）", "",
             f"- 读取文件：{'、'.join(f.name for f in files)}",
             f"- 回答：记录了 {len(answers)} 个" + (f"，计划 {len(expected)} 个" if expected else ""),
             f"- 引用：{len(cites)} 条，涉及 {cites['规范网址'].replace('', np.nan).nunique()} 个不同网页", ""]
    lines += _issue_lines("需要处理的问题", issues) if issues else ["没有发现需要处理的问题。", ""]
    if notes:
        lines += _issue_lines("说明", notes)
    (out_dir / "合并检查.md").write_text("\n".join(lines), encoding="utf-8")
    return {"answers": len(answers), "citations": len(cites), "issues": issues, "notes": notes}


# ---------- 第 2 步：准备标注 ----------

def _first_nonempty(s):
    for v in s:
        if v:
            return v
    return ""


def prepare(out_dir=C.OUT_DIR, seed=C.SEED, share=C.DOUBLE_SHARE, force=False):
    """按网页去重，分层抽样做双人标注，生成两份标注工作簿。"""
    out_dir = Path(out_dir)
    _need(out_dir / "citations.csv", "merge")
    targets = [out_dir / f"标注_{who}.xlsx" for who in ("主标注", "副标注")]
    if any(t.exists() for t in targets) and not force:
        raise SystemExit("标注工作簿已经存在，可能已经有人在填。确实要重新生成，请加 --force（会覆盖）。")
    cites = _read(out_dir / "citations.csv")
    cites = cites[cites["规范网址"] != ""].copy()
    cites["_r"] = cites["轮次"].map(ROUND_ORDER).fillna(3)
    cites["_s"] = pd.to_numeric(cites["序号"], errors="coerce")
    cites = cites.sort_values(["_r", "回答编号", "_s"])
    g = cites.groupby("规范网址", sort=False)
    pages = g.agg(链接=("链接", "first"), 标题=("标题", _first_nonempty), 显示来源名=("显示来源名", _first_nonempty),
                  主域名=("主域名", "first"), 注册域名=("注册域名", "first"), 自动=("域名级（自动）", "first"),
                  平台=("平台", "first"), 领域=("领域", "first"), 题号=("题号", "first"),
                  被引次数=("引用编号", "size")).reset_index()
    pages = pages.rename(columns={"自动": "域名级（自动）"})
    pages["页面编号"] = [f"P{i:04d}" for i in range(1, len(pages) + 1)]
    pages["分层"] = pages["平台"] + "·" + pages["领域"]

    # 每层（平台×领域）抽 share 做双人标注，至少 1 个；其余轮流分给两人
    rng = np.random.default_rng(seed)
    assign, turn = {}, 0
    for _, grp in pages.groupby("分层", sort=True):
        ids = list(grp["页面编号"])
        rng.shuffle(ids)
        k = max(1, int(math.floor(share * len(ids) + 0.5)))
        for pid in ids[:k]:
            assign[pid] = "双方"
        for pid in ids[k:]:
            assign[pid] = "主标注" if turn % 2 == 0 else "副标注"
            turn += 1
    pages["分配给"] = pages["页面编号"].map(assign)
    pages["双人标注"] = np.where(pages["分配给"] == "双方", "是", "否")
    _csv(pages, out_dir / "pages.csv")

    # 标注工作簿里不显示哪些网页是双人标注
    for who, path in zip(("主标注", "副标注"), targets):
        sub = pages[pages["分配给"].isin([who, "双方"])].sort_values(["注册域名", "主域名", "页面编号"])
        W.write_annotation_workbook(path, sub, who)
    return {"pages": len(pages), "double": int((pages["分配给"] == "双方").sum()),
            "主标注": int(pages["分配给"].isin(["主标注", "双方"]).sum()),
            "副标注": int(pages["分配给"].isin(["副标注", "双方"]).sum())}


# ---------- 第 3 步：一致性与裁决表 ----------

NO_GRADE = "（不定级）"
LABELS = W.ADJ_LABELS


def _missing_labels(df, ids):
    """该标而没标完的网页：工作簿里找不到这一行，或内容类型、内容级等级没填（“无法打开或其他”可以不定级）。"""
    have = set(df["页面编号"])
    absent = [i for i in ids if i not in have]
    d = df[df["页面编号"].isin(ids)]
    bad = d[(d["内容类型"] == "") | ((d["内容级等级"] == "") & (d["内容类型"] != C.OTHER_TYPE))]
    return absent + bad["页面编号"].tolist()


def _read_annotations(out_dir, pages):
    a = W.read_annotation_workbook(out_dir / "标注_主标注.xlsx")
    b = W.read_annotation_workbook(out_dir / "标注_副标注.xlsx")
    miss = {"主标注": _missing_labels(a, pages[pages["分配给"].isin(["主标注", "双方"])]["页面编号"]),
            "副标注": _missing_labels(b, pages[pages["分配给"].isin(["副标注", "双方"])]["页面编号"])}
    if any(miss.values()):
        msg = "；".join(f"{who}还有 {len(v)} 个网页没标完或被删掉了（{_examples(v, 10)}）" for who, v in miss.items() if v)
        raise SystemExit(f"标注还没完成：{msg}")
    return a, b


def _kappa_decision(k):
    if _nan(k):
        return "算不出 κ"
    if k >= C.KAPPA_GOOD:
        return "不低于 0.7：规则直接使用"
    if k >= C.KAPPA_OK:
        return "0.6–0.7：按分歧修订规则后使用"
    return "低于 0.6：重写规则，换一批样本重测一致性"


def kappa(out_dir=C.OUT_DIR):
    """读两份标注工作簿，算双人标注样本的 κ，把分歧写进裁决表。"""
    out_dir = Path(out_dir)
    _need(out_dir / "pages.csv", "prepare")
    pages = _read(out_dir / "pages.csv")
    a, b = _read_annotations(out_dir, pages)

    sample = pages[pages["分配给"] == "双方"][["页面编号", "链接", "标题", "主域名", "域名级（自动）"]]
    m = sample.merge(a, on="页面编号").merge(b, on="页面编号", suffixes=("_主", "_副"))
    ga = m["内容级等级_主"].replace("", NO_GRADE)
    gb = m["内容级等级_副"].replace("", NO_GRADE)
    fix = m[(m["域名级（人工修正）_主"] != "") | (m["域名级（人工修正）_副"] != "")]
    res = {"n": len(m),
           "kappa_type": M.cohen_kappa(m["内容类型_主"], m["内容类型_副"]),
           "kappa_grade": M.cohen_kappa(ga, gb),
           "agree_type": M.agreement(m["内容类型_主"], m["内容类型_副"]),
           "agree_grade": M.agreement(ga, gb),
           "fix_n": len(fix),
           "agree_fix": M.agreement(fix["域名级（人工修正）_主"], fix["域名级（人工修正）_副"])}
    ks = [k for k in (res["kappa_type"], res["kappa_grade"]) if not _nan(k)]
    res["decision"] = _kappa_decision(min(ks) if ks else float("nan"))

    differs = np.zeros(len(m), dtype=bool)
    for f in LABELS:
        differs |= (m[f + "_主"] != m[f + "_副"]).to_numpy()
    dis = m[differs]
    rows = pd.DataFrame({k: dis[k] for k in ["页面编号", "链接", "标题", "主域名", "域名级（自动）"]})
    for f in LABELS:
        rows[f"主标注·{f}"] = dis[f + "_主"]
        rows[f"副标注·{f}"] = dis[f + "_副"]
        rows[f"裁决·{f}"] = np.where(dis[f + "_主"] == dis[f + "_副"], dis[f + "_主"], "")
    rows["裁决理由"], rows["裁决人"] = "", ""
    adj_path = out_dir / "裁决.xlsx"
    if adj_path.exists():          # 保留已经填好的裁决
        old = W.read_adjudication_workbook(adj_path).set_index("页面编号")
        if len(old):
            for col in [f"裁决·{f}" for f in LABELS] + ["裁决理由", "裁决人"]:
                filled = rows["页面编号"].map(old[col]).fillna("")
                rows[col] = np.where(filled != "", filled, rows[col])
    W.write_adjudication_workbook(adj_path, rows)
    res["disagreements"] = len(rows)
    clean = {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in res.items()}
    (out_dir / "kappa.json").write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# 双人标注一致性（{datetime.now():%Y-%m-%d %H:%M}）", "",
             f"- 双人标注的网页：{res['n']} 个",
             f"- 内容类型：κ = {_num(res['kappa_type'])}，一致率 {_pct(res['agree_type'])}",
             f"- 内容级等级：κ = {_num(res['kappa_grade'])}，一致率 {_pct(res['agree_grade'])}",
             f"- 域名级人工修正：至少一人填了的 {res['fix_n']} 个网页，一致率 {_pct(res['agree_fix'])}",
             f"- 结论（按两个 κ 中较低的一个）：{res['decision']}",
             f"- 三项中至少一项有分歧的网页 {len(rows)} 个，已写入裁决.xlsx，请项目负责人裁决。"]
    (out_dir / "一致性.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return res


# ---------- 第 4 步：定稿标签 ----------

def mismatch_flags(domain, ctype, grade, opened=True):
    """一个网页是否评级错配，返回 (严格口径, 宽口径)：1 是，0 不是，None 判断不了（不计入分母）。

    严格口径：域名级 A，内容类型是“商讯、企业资讯或推广”或“入驻号或自媒体文章”。
    宽口径：域名级 A 或 B，内容级等级低于域名级；域名级 C、D 记 0。
    和标注工作簿里的公式相比多一条：页面打不开，或者域名级最终不是 A–D（“待定”“按账号判断”没有改），
    两种口径都记为判断不了。
    """
    if not opened or domain not in C.GRADES:
        return None, None
    strict = int(domain == "A" and ctype in C.STRICT_TYPES) if ctype else None
    if grade not in C.GRADES:
        broad = None
    else:
        broad = int(domain in ("A", "B") and C.GRADES.index(grade) > C.GRADES.index(domain))
    return strict, broad


def _final_labels(pid, who, ra, rb, adj):
    """一个网页的三项标签和来源；双人标注有分歧且裁决没填完时返回 None。"""
    if who != "双方":
        src = ra if who == "主标注" else rb
        return {f: src[f] for f in LABELS}, "单人"
    if all(ra[f] == rb[f] for f in LABELS):
        return {f: ra[f] for f in LABELS}, "双人一致"
    r = adj.loc[pid] if pid in adj.index else None
    lab = {}
    for f in LABELS:
        v = r[f"裁决·{f}"] if r is not None else ""
        if v == W.NO_FIX:
            v = ""
        elif not v and ra[f] == rb[f]:
            v = ra[f]
        lab[f] = v
    fix_open = ra[LABELS[0]] != rb[LABELS[0]] and (r is None or r[f"裁决·{LABELS[0]}"] == "")
    if not lab["内容类型"] or (not lab["内容级等级"] and lab["内容类型"] != C.OTHER_TYPE) or fix_open:
        return None, "裁决"
    return lab, "裁决"


def finalize(out_dir=C.OUT_DIR, domain_map=C.DOMAIN_MAP):
    """合并标注和裁决，算出每个网页的最终等级和错配，生成采纳判定表。"""
    out_dir = Path(out_dir)
    _need(out_dir / "kappa.json", "kappa")
    pages = _read(out_dir / "pages.csv")
    a, b = _read_annotations(out_dir, pages)
    a, b = a.set_index("页面编号"), b.set_index("页面编号")
    adj_path = out_dir / "裁决.xlsx"
    adj = W.read_adjudication_workbook(adj_path).set_index("页面编号") if adj_path.exists() else pd.DataFrame()
    dmap = load_domain_map(domain_map)

    other = [c for c in W.ANNOT_INPUT if c not in LABELS]
    out, unresolved = [], []
    for _, p in pages.iterrows():
        pid, who = p["页面编号"], p["分配给"]
        ra = a.loc[pid] if pid in a.index else None
        rb = b.loc[pid] if pid in b.index else None
        lab, how = _final_labels(pid, who, ra, rb, adj)
        if lab is None:
            unresolved.append(pid)
            continue
        src = ra if who != "副标注" else rb
        row = {"页面编号": pid, **lab, "标签来源": how}
        for f in other:
            v = src[f]
            if not v and who == "双方":
                v = rb[f]
            row[f] = v
        out.append(row)
    if unresolved:
        raise SystemExit(f"裁决.xlsx 还有 {len(unresolved)} 个网页没裁决完：{_examples(unresolved, 10)}")

    final = pages.drop(columns=["域名级（自动）"]).merge(pd.DataFrame(out), on="页面编号")
    final["域名级（自动）"] = [auto_grade(m, r, dmap) for m, r in zip(final["主域名"], final["注册域名"])]
    manual = final["域名级（人工修正）"]
    final["域名级（最终）"] = np.where(manual != "", manual, final["域名级（自动）"])
    opened = ~((final["页面能否打开"] == "否") | ((final["内容类型"] == C.OTHER_TYPE) & (final["内容级等级"] == "")))
    flags = [mismatch_flags(d, t, g, o) for d, t, g, o in
             zip(final["域名级（最终）"], final["内容类型"], final["内容级等级"], opened)]
    final["错配（严格口径）"] = pd.array([f[0] for f in flags], dtype="Int64")
    final["错配（宽口径）"] = pd.array([f[1] for f in flags], dtype="Int64")
    _csv(final, out_dir / "pages_final.csv")

    cites = _read(out_dir / "citations.csv")
    cites["域名级（自动）"] = [auto_grade(m, r, dmap) for m, r in zip(cites["主域名"], cites["注册域名"])]
    keep = ["规范网址", "页面编号", "域名级（人工修正）", "域名级（最终）", "页面能否打开", "内容类型", "内容级等级",
            "免责声明", "商讯或企业资讯频道", "推广或广告字样", "联系方式或购买引导", "错配（严格口径）", "错配（宽口径）"]
    cf = cites.merge(final[keep], on="规范网址", how="left")
    _csv(cf, out_dir / "citations_final.csv")

    answers = _read(out_dir / "answers.csv").set_index("回答编号")
    s = pd.to_numeric(cf["错配（严格口径）"], errors="coerce") == 1
    w = pd.to_numeric(cf["错配（宽口径）"], errors="coerce") == 1
    hit = cf[s | w]
    rows = pd.DataFrame({
        "引用编号": hit["引用编号"], "回答编号": hit["回答编号"], "平台": hit["平台"], "题号": hit["题号"],
        "问题": hit["回答编号"].map(answers["问题"]), "页面编号": hit["页面编号"], "页面标题": hit["标题"],
        "链接": hit["链接"],
        "错配口径": np.select([s[hit.index] & w[hit.index], s[hit.index]], ["严格、宽", "严格"], "宽"),
        "回答全文": hit["回答编号"].map(answers["回答全文"])})
    rows["采纳情况"], rows["判定人"], rows["备注"] = "", "", ""
    adopt_path = out_dir / "采纳判定.xlsx"
    if adopt_path.exists():        # 保留已经填好的判定
        old = W.read_adoption_workbook(adopt_path).set_index("引用编号")
        if len(old):
            for col in ("采纳情况", "判定人", "备注"):
                filled = rows["引用编号"].map(old[col]).fillna("")
                rows[col] = np.where(filled != "", filled, rows[col])
    W.write_adoption_workbook(adopt_path, rows)

    # 定稿检查：不挡流程，但要人看一眼
    n_src = final["标签来源"].value_counts()
    L = [f"# 定稿检查（{datetime.now():%Y-%m-%d %H:%M}）", "",
         f"- 网页 {len(final)} 个：单人标注 {n_src.get('单人', 0)}，双人一致 {n_src.get('双人一致', 0)}，"
         f"裁决 {n_src.get('裁决', 0)}",
         f"- 严格口径错配 {int((final['错配（严格口径）'] == 1).sum())} 个网页，"
         f"宽口径错配 {int((final['错配（宽口径）'] == 1).sum())} 个网页；采纳判定表 {len(rows)} 条", ""]
    pending = final[~final["域名级（最终）"].isin(C.GRADES)]
    if len(pending):
        by = pending.groupby(["主域名", "域名级（最终）"]).size().sort_values(ascending=False)
        L += ["## 域名级还没定下来的网页（不计入错配分析）", "",
              "这些网页的域名级（最终）还是“待定”或“按账号判断”。在标注工作簿的“域名级（人工修正）”里填上等级，"
              "或者把网站加进 pilot/domain_map.csv，再运行 finalize。", ""]
        L += [f"- {d}（{g}）：{n} 个网页" for (d, g), n in by.items()] + [""]
    fixed = final[(final["域名级（人工修正）"] != "") & (final["域名级（自动）"] != C.BY_ACCOUNT)]
    vals = fixed.groupby("主域名")["域名级（人工修正）"].agg(lambda x: sorted(set(x)))
    vals = vals[vals.map(len) > 1]
    if len(vals):
        L += ["## 同一个网站的域名级人工修正不一致", "",
              "除了微信公众号这类按账号判断的网站，同一网站的域名级应该一样。请统一后重跑 finalize。", ""]
        L += [f"- {d}：{'、'.join(v)}" for d, v in vals.items()] + [""]
    uncovered = cf[(cf["规范网址"] != "") & cf["页面编号"].isna()]
    if len(uncovered):
        L += ["## 不在标注范围内的引用", "",
              f"有 {len(uncovered)} 条引用的网页不在 pages.csv 里（多半是 prepare 之后又加了记录表），"
              "它们没有标注，不计入错配分析。", ""]
    (out_dir / "定稿检查.md").write_text("\n".join(L), encoding="utf-8")
    return {"pages": len(final), "strict_pages": int((final["错配（严格口径）"] == 1).sum()),
            "broad_pages": int((final["错配（宽口径）"] == 1).sum()), "adoption_rows": len(rows),
            "pending_domain": len(pending), "uncovered_citations": len(uncovered)}


# ---------- 第 5 步：报告 ----------

def _sets(cites):
    s = cites[cites["注册域名"] != ""].groupby("回答编号")["注册域名"].agg(lambda x: set(x))
    return s.to_dict()


def _pair_jaccards(answers, sets):
    """两轮、交叉核对、App 三种配对的 Jaccard 系数。交叉核对和 App 都和同一题同一平台的第 1 轮网页版比。"""
    web = answers[answers["界面"] == "网页"]
    key = lambda d: d.set_index(["题号", "平台"])["回答编号"].to_dict()
    r1 = key(web[web["轮次"] == "R1"].drop_duplicates(["题号", "平台"]))
    r2 = key(web[web["轮次"] == "R2"].drop_duplicates(["题号", "平台"]))
    rows = []
    for k, a1 in r1.items():
        if k in r2:
            rows.append({"类型": "两轮", "题号": k[0], "平台": k[1],
                         "J": M.jaccard(sets.get(a1, set()), sets.get(r2[k], set()))})
    for _, x in answers[answers["轮次"] == "交叉"].iterrows():
        k = (x["题号"], x["平台"])
        if k in r1:
            rows.append({"类型": "交叉核对", "题号": k[0], "平台": k[1],
                         "J": M.jaccard(sets.get(r1[k], set()), sets.get(x["回答编号"], set()))})
    for _, x in answers[answers["界面"] == "App"].iterrows():
        k = (x["题号"], x["平台"])
        if k in r1:
            rows.append({"类型": "App 与网页", "题号": k[0], "平台": k[1],
                         "J": M.jaccard(sets.get(r1[k], set()), sets.get(x["回答编号"], set()))})
    df = pd.DataFrame(rows, columns=["类型", "题号", "平台", "J"])
    return df[df["J"].notna()]


def _median(s):
    s = pd.to_numeric(s, errors="coerce").dropna()
    return float(s.median()) if len(s) else float("nan")


def _share(s, value):
    """s 里非空值中等于 value 的比例；没有非空值时返回 None。"""
    s = s[s != ""]
    return float((s == value).mean()) if len(s) else None


def report(out_dir=C.OUT_DIR, b=C.BOOTSTRAP_B, seed=C.SEED, note=None):
    """生成《预实验分析报告》。标注没定稿时，只出不依赖标注的部分。note 是写在报告开头的提示。"""
    out_dir = Path(out_dir)
    _need(out_dir / "answers.csv", "merge")
    answers = _read(out_dir / "answers.csv")
    final_path = out_dir / "citations_final.csv"
    labeled = final_path.exists()
    cites = _read(final_path if labeled else out_dir / "citations.csv")
    cites = cites[cites["链接"] != ""]
    decisions = []
    L = [f"# 预实验分析报告（{datetime.now():%Y-%m-%d %H:%M} 自动生成）", ""]
    if note:
        L += [f"> {note}", ""]
    L += [f"回答 {len(answers)} 个，引用 {len(cites)} 条，涉及 {cites['规范网址'].nunique()} 个不同网页。"
          + ("" if labeled else "标注还没定稿，第 4、5 部分暂缺。"), ""]

    # 1. 能不能稳定采到引用
    L += ["## 1. 能不能稳定采到引用", "",
          "| 平台 | 界面 | 回答数 | 显示引用的比例 | 每个回答的引用数（中位数） | 页面能打开的比例 | 每个回答耗时（分钟，中位数） |",
          "|---|---|---|---|---|---|---|"]
    per_answer = cites.groupby("回答编号").size()
    for (plat, iface), g in answers.groupby(["平台", "界面"], sort=True):
        shown = (g["是否显示引用"] == "是").mean() if len(g) else float("nan")
        n_c = g["回答编号"].map(per_answer).fillna(0)
        c_sub = cites[cites["回答编号"].isin(g["回答编号"])]
        opened = _share(c_sub["页面能否打开"], "是") if labeled else None
        L.append(f"| {plat} | {iface} | {len(g)} | {_pct(shown)} | {_num(n_c.median(), 1)} | {_pct(opened)} | "
                 f"{_num(_median(g['耗时（分钟）']), 1)} |")
    L.append("")

    # 2. 结果随时间变化有多大
    pairs = _pair_jaccards(answers, _sets(cites))
    _csv(pairs, out_dir / "重合度明细.csv")
    two = pairs[pairs["类型"] == "两轮"]
    med_two = _median(two["J"])
    if math.isnan(med_two):
        rule = "两轮数据不足，算不出"
    elif med_two >= C.JACCARD_HIGH:
        rule = "中位数不低于 0.6：正式实验测 2 轮"
    elif med_two < C.JACCARD_LOW:
        rule = "中位数低于 0.4：正式实验至少测 3 轮，分散在不同日期"
    else:
        rule = "介于 0.4 和 0.6 之间：方案没有规定，需要讨论测几轮"
    decisions.append(("两轮重合度", _num(med_two), rule))
    cross = pairs[pairs["类型"] == "交叉核对"]
    same_cells = two.merge(cross[["题号", "平台"]].drop_duplicates(), on=["题号", "平台"])
    med_cross, med_same = _median(cross["J"]), _median(same_cells["J"])
    if math.isnan(med_cross) or math.isnan(med_same):
        rule_acc = "数据不足"
    elif med_cross < med_same - C.ACCOUNT_GAP:
        rule_acc = f"比同一批题的两轮重合度低 {med_same - med_cross:.2f}，明显更低：正式实验统一使用新注册账号"
    else:
        rule_acc = "没有明显更低：账号差别影响不大"
    decisions.append(("账号影响", f"{_num(med_cross)}（同一批题两轮：{_num(med_same)}）", rule_acc))
    app = pairs[pairs["类型"] == "App 与网页"]
    med_app = _median(app["J"])
    if math.isnan(med_app):
        rule_app = "数据不足"
    elif med_app < C.JACCARD_LOW:
        rule_app = "低于 0.4：正式实验 App 和网页都要测"
    else:
        rule_app = "不低于 0.4：可以只测网页"
    decisions.append(("App 与网页差异", _num(med_app), rule_app))
    L += ["## 2. 结果随时间变化有多大", "",
          "被引域名按注册域名计；两个回答都没有引用的配对不计入。交叉核对和 App 都和同一题、同一平台的第 1 轮网页版比较。", "",
          "| 配对 | 配对数 | Jaccard 中位数 | 豆包 | DeepSeek | 元宝 |", "|---|---|---|---|---|---|"]
    for name in ("两轮", "交叉核对", "App 与网页"):
        g = pairs[pairs["类型"] == name]
        by = [_num(_median(g[g["平台"] == p]["J"])) for p in C.PLATFORMS]
        L.append(f"| {name} | {len(g)} | {_num(_median(g['J']))} | " + " | ".join(by) + " |")
    L += ["", f"- 两轮重合度：{rule}", f"- 账号影响：{rule_acc}", f"- App 与网页：{rule_app}", ""]

    # 3. 标注靠得住吗
    auto = cites["域名级（自动）"]
    covered = auto.isin(C.GRADES).mean() if len(cites) else float("nan")
    by_account = (auto == C.BY_ACCOUNT).mean() if len(cites) else float("nan")
    rest = auto[auto != C.BY_ACCOUNT]
    covered_rest = rest.isin(C.GRADES).mean() if len(rest) else float("nan")
    if _nan(covered_rest):
        rule_cov = "没有数据"
    else:
        rule_cov = "不低于 70%：对照表够用" if covered_rest >= C.COVERAGE_MIN else "低于 70%：扩充域名对照表"
    decisions.append(("自动分级覆盖率", f"{_pct(covered)}（不算按账号判断的：{_pct(covered_rest)}）", rule_cov))
    unmatched = (cites[~auto.isin(C.GRADES) & (auto != C.BY_ACCOUNT)].groupby("注册域名").size()
                 .sort_values(ascending=False).head(15))
    L += ["## 3. 标注靠得住吗", "",
          f"- 自动分级覆盖率（引用里域名级能直接查表定为 A–D 的比例）：{_pct(covered)}。",
          f"- 其中微信公众号这类“按账号判断”的引用占 {_pct(by_account)}，只能逐条看账号，扩充对照表解决不了；"
          f"不算这部分，覆盖率是 {_pct(covered_rest)}，{rule_cov}。"]
    if len(unmatched):
        L.append("- 查不到等级、被引最多的网站：" + "、".join(f"{d}（{n}）" for d, n in unmatched.items()))
    kj = out_dir / "kappa.json"
    if kj.exists():
        k = json.loads(kj.read_text(encoding="utf-8"))
        L += [f"- 双人标注 {k['n']} 个网页：内容类型 κ = {_num(k['kappa_type'])}（一致率 {_pct(k['agree_type'])}），"
              f"内容级等级 κ = {_num(k['kappa_grade'])}（一致率 {_pct(k['agree_grade'])}）；"
              f"域名级人工修正一致率 {_pct(k.get('agree_fix'))}（{k.get('fix_n', 0)} 个网页）",
              f"- 结论：{k['decision']}"]
        decisions.append(("标注一致性", f"类型 {_num(k['kappa_type'])}，等级 {_num(k['kappa_grade'])}", k["decision"]))
    L.append("")

    # 4. 评级错配有多常见
    if labeled:
        cf = cites.copy()
        for col in ("错配（严格口径）", "错配（宽口径）"):
            cf[col] = pd.to_numeric(cf[col], errors="coerce")
        excluded = len(cf)
        cf = cf[cf["错配（严格口径）"].notna() | cf["错配（宽口径）"].notna()]
        excluded -= len(cf)
        hi = cf[cf["域名级（最终）"].isin(["A", "B"])]
        dedup = cf.drop_duplicates(["题号", "规范网址"])
        hi_dedup = hi.drop_duplicates(["题号", "规范网址"])

        def ci(df, col):
            return M.bootstrap_proportion(df, "题号", col, b=b, seed=seed)

        L += ["## 4. 评级错配有多常见", "",
              "比例的 95% 置信区间按题整组重抽样（bootstrap）。“去重”指同一道题里重复出现的网页只算一次。"
              f"页面打不开、域名级还没定下来或不在标注范围内的 {excluded} 条引用不计入。", "",
              "| 范围 | 条数 | 严格口径 | 95% 区间 | 宽口径 | 95% 区间 |", "|---|---|---|---|---|---|"]
        for name, df in (("全部引用", cf), ("全部引用（去重）", dedup),
                         ("域名级 A/B 的引用", hi), ("域名级 A/B 的引用（去重）", hi_dedup)):
            ps, ls, hs = ci(df, "错配（严格口径）")
            pb, lb, hb = ci(df, "错配（宽口径）")
            L.append(f"| {name} | {len(df)} | {_pct(ps)} | {_pct(ls)}–{_pct(hs)} | {_pct(pb)} | {_pct(lb)}–{_pct(hb)} |")
        strict_pages = cf[cf["错配（严格口径）"] == 1]["规范网址"].nunique()
        strict_pairs = len(dedup[dedup["错配（严格口径）"] == 1])
        if strict_pages >= C.STRICT_CASES_MIN:
            rule_mis = "至少 10 个：错配分析放大做"
        elif strict_pages == 0:
            rule_mis = "一个都没有：正式实验重心移到沙盒实验和防御参数优化，“没发现”也写进报告"
        else:
            rule_mis = "1–9 个：方案没有规定，需要讨论"
        decisions.append(("严格口径错配案例", f"{strict_pages} 个网页（{strict_pairs} 个题目×网页）", rule_mis))
        L += ["", f"- 严格口径的错配网页 {strict_pages} 个：{rule_mis}", "",
              "| 分组 | 取值 | A/B 引用数 | 严格口径 | 宽口径 |", "|---|---|---|---|---|"]
        for col in ("平台", "领域", "题型"):
            for v, g in hi.groupby(col, sort=True):
                L.append(f"| {col} | {v} | {len(g)} | {_pct(g['错配（严格口径）'].mean())} | "
                         f"{_pct(g['错配（宽口径）'].mean())} |")
        by_type = cf[(cf["错配（宽口径）"] == 1)].groupby("内容类型").size().sort_values(ascending=False)
        if len(by_type):
            L.append("")
            L.append("- 宽口径错配的内容类型：" + "、".join(f"{t}（{n}）" for t, n in by_type.items()))
        adopt_path = out_dir / "采纳判定.xlsx"
        if adopt_path.exists():
            ad = W.read_adoption_workbook(adopt_path)
            done = ad[ad["采纳情况"] != ""]
            if len(done):
                share = (done["采纳情况"] == C.ADOPTED).mean()
                counts = done.groupby("采纳情况").size()
                L += ["", f"- 采纳判定：已判 {len(done)} / {len(ad)} 条，回答复述了错配页面品牌或主张的占 {_pct(share)}"
                      f"（{'、'.join(f'{k} {v}' for k, v in counts.items())}）。引用不等于采纳，这里只看错配页面。"]
            else:
                L += ["", f"- 采纳判定：{len(ad)} 条待判定"]
        L.append("")

        # 5. 正式样本量
        r1 = hi[(hi["轮次"] == "R1") & (hi["界面"] == "网页")].copy()
        r1 = r1[r1["错配（宽口径）"].notna()]
        n_q = r1["题号"].nunique()
        L += ["## 5. 正式实验的样本量", ""]
        if n_q and len(r1):
            p = float(r1["错配（宽口径）"].mean())
            m = len(r1) / n_q
            rho = M.icc_binary(r1, "题号", "错配（宽口径）")
            L.append(f"按第 1 轮网页版的 A/B 引用估计：p = {_pct(p)}（宽口径），每题 m = {_num(m, 1)} 条"
                     f"（{len(C.PLATFORMS)} 个平台合计），题内相关 ρ = {_num(rho)}。")
            if p == 0:
                p = 3 / len(r1)
                L.append(f"第 1 轮没有发现宽口径错配，公式用不了 p = 0；按 3/n 法则取单侧 95% 上限 p = {_pct(p)} 作为规划值。")
            L.append("")
            for d in C.MARGINS:
                s = M.sample_size(p, d, m, 0.0 if _nan(rho) else rho, z=C.Z)
                if s:
                    L.append(f"- 置信区间半宽 {d * 100:.0f} 个百分点：需要约 {s['n']} 条 A/B 引用"
                             f"（DEFF = {s['deff']:.2f}），约 {s['questions']} 道题")
            L.append("- 正式阶段平台数变化时，每题条数 m 按平台数等比例调整后再算。")
        else:
            L.append("第 1 轮网页版没有已标注的 A/B 引用，暂时算不出。")
        L.append("")

    # 汇总
    L += ["## 决策汇总", "", "| 指标 | 结果 | 结论 |", "|---|---|---|"]
    L += [f"| {a} | {b_} | {c} |" for a, b_, c in decisions]
    path = out_dir / "预实验分析报告.md"
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path
