"""预实验分析的六个步骤：merge → supplement → prepare → kappa → finalize → report。

每一步读上一步的输出（都在 out_dir 里），写自己的输出。输出先写成临时文件，全部写好后才替换正式文件，
中途出错不会留下一半新、一半旧的结果。

任何一步都可以重跑。已经填过的裁决和采纳判定，只在对应的材料没变时沿用：裁决要求链接和两人的标注都没变，
采纳判定要求链接和回答全文都没变；没有沿用的列在一致性.md、定稿检查.md 里。
kappa 和 finalize 把用到的输入记成指纹（kappa.json、finalize.json 里的 inputs）。上游改过之后，finalize 会要求
先重跑 kappa，report 不用过期的定稿结果和一致性结果。改了 pilot/domain_map.csv 或补定表之后，标注还没生成的从
supplement 重跑，已经定稿的从 finalize 重跑。

10/26 起按《标注开始前要大家定的六件事》：对照表查不到等级的网站先补定（supplement），只给网站代理评级为 A、B 的
网页做页面判定，标注工作簿不显示代理评级，finalize 再合并代理评级、算错配。代码里的“域名级”就是网站代理评级，
“页面判定”是手册第一版的“内容级等级”。
"""
import hashlib
import json
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import numpy as np
import pandas as pd

from . import config as C
from . import metrics as M
from . import workbooks as W
from .domains import auto_grade, describe, load_account_platforms, load_domain_map, wrapper_problem

PLATFORM_ALIASES = {"deepseek": "DeepSeek", "深度求索": "DeepSeek", "腾讯元宝": "元宝",
                    "通义千问": "千问", "阿里千问": "千问", "通义": "千问", "qwen": "千问"}
ROUND_ORDER = {"R1": 0, "R2": 1, "交叉": 2}
ROLES = ("主标注", "副标注")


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


def _now():
    return f"{datetime.now():%Y-%m-%d %H:%M}"


# ---------- 写文件和指纹 ----------

def _csv_writer(df):
    return lambda path: df.to_csv(path, index=False, encoding="utf-8-sig")


def _text_writer(text):
    return lambda path: Path(path).write_text(text, encoding="utf-8")


def _json_writer(obj):
    return _text_writer(json.dumps(obj, ensure_ascii=False, indent=1))


def _write_all(out_dir, items):
    """items 是 {文件名: 写入函数}。先全部写成临时文件，都写好了再逐个替换正式文件；中途出错，正式文件不动。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in items:                  # Windows 上 Excel 开着的文件替换不了，先查，免得只替换了一半
        target = out_dir / name
        if target.exists():
            try:
                with open(target, "r+b"):
                    pass
            except PermissionError:
                raise SystemExit(f"{target} 正被别的程序占用（多半是 Excel 开着），关掉后重跑") from None
    tmps = []
    try:
        for name, write in items.items():
            target = out_dir / name
            tmp = target.with_name(f"{target.stem}.tmp{target.suffix}")
            tmps.append((tmp, target))
            write(tmp)
        for tmp, target in tmps:
            os.replace(tmp, target)
    finally:
        for tmp, _ in tmps:
            tmp.unlink(missing_ok=True)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _sha_file(path):
    path = Path(path)
    return _sha(path.read_bytes()) if path.exists() else ""


def _sha_frame(df):
    """表格内容的指纹，和行的先后无关。换行固定为 \\n，Windows 和 Linux 上算出来一样。"""
    d = df.astype(str)
    if len(d):
        d = d.sort_values(list(d.columns), kind="mergesort")
    return _sha(d.to_csv(index=False, lineterminator="\n").encode("utf-8"))


# ---------- 第 1 步：合并记录表 ----------

ANSWER_COLS = ["回答编号", "轮次", "成员", "平台", "界面", "账号编号", "题号", "开始时间", "结束时间", "耗时（分钟）",
               "模型与模式", "是否显示引用", "引用数", "回答全文", "截图文件名", "异常说明"]
ANSWER_TEXT = ["回答编号", "轮次", "成员", "界面", "账号编号", "题号", "模型与模式", "是否显示引用", "回答全文",
               "截图文件名", "异常说明"]
CITE_COLS = ["回答编号", "序号", "标题", "链接", "显示来源名", "采集备注"]
PLAN_KEYS = ["成员", "轮次", "题号", "平台", "界面"]
TIME_ISSUES = {
    "没填开始或结束时间": "没填开始或结束时间（耗时没有算）",
    "开始或结束时间的写法读不出来": "开始或结束时间的写法读不出来（耗时没有算；请写成“2026-10-21 19:05”或“19:05”）",
    "结束时间早于开始时间": "结束时间早于开始时间（耗时没有算）",
}


def _plan_ids(p):
    p = p.copy()
    for k in PLAN_KEYS:
        p[k] = p[k].map(W._text) if k in p.columns else ""
    p["平台"] = p["平台"].map(_platform)
    p["题号"] = p["题号"].str.upper()
    p["回答编号"] = p["轮次"] + "-" + p["成员"] + "-" + p["题号"] + "-" + p["平台"] + "-" + p["界面"]
    return p


def _dedupe_answers(answers, cites, issues, notes):
    """同一个回答编号出现不止一次（多半是记录表复制了一份）：只用第一次出现的记录和它所在文件里的引用。

    回答的各栏和这个回答的引用都相同，记为说明；有任何不同（可能其中一份是改过的），记为问题，请核对后删掉
    不要的那份。"""
    dup = answers["回答编号"].duplicated(keep="first")
    if not dup.any():
        return answers.reset_index(drop=True)
    sig = ["序号", "标题", "链接", "显示来源名", "采集备注"]

    def cite_sig(aid, src):
        sub = cites[(cites["回答编号"] == aid) & (cites["来源文件"] == src)]
        return sorted(tuple(x) for x in sub[sig].itertuples(index=False))

    first = answers[~dup].set_index("回答编号")
    same, differ = [], []
    for _, r in answers[dup].iterrows():
        f0 = first.loc[r["回答编号"]]
        what = [k for k in ANSWER_COLS[1:] if W._text(f0[k]) != W._text(r[k])]     # 第一列是回答编号本身
        if cite_sig(r["回答编号"], f0["来源文件"]) != cite_sig(r["回答编号"], r["来源文件"]):
            what.append("引用")
        files = f"{f0['来源文件']}、{r['来源文件']}"
        if what:
            differ.append(f"{r['回答编号']}（{files}；{'、'.join(what)}不同）")
        else:
            same.append(f"{r['回答编号']}（{files}）")
    if differ:
        issues["同一个回答编号记了不止一次、内容有出入（只用第一次的记录；请核对，删掉不要的那份）"] = differ
    if same:
        notes["同一个回答在几个文件里重复出现、内容完全相同（只用第一次的记录）"] = same
    return answers[~dup].reset_index(drop=True)


def _borrow(x, level, ref):
    """x 缺的日期（level 为 time）或年份（level 为 md）从 ref 补上；补不上（如 2 月 29 日补到平年）返回 None。"""
    if level == "time":
        return datetime.combine(ref.date(), x.time())
    try:
        return x.replace(year=ref.year)
    except ValueError:
        return None


def _duration(start, end):
    """由开始、结束时间算耗时（分钟），返回 (耗时, 问题, 说明)，没有问题、说明的为 None。

    一端只填了时刻（或只有月日）时，日期（或年份）按另一端补。有一端只填了时刻、结束早于开始的，按过了午夜算。
    两端都有日期、结束却早于开始的，算问题，不出耗时。耗时超过 C.MAX_MINUTES 分钟的照样给出，但算问题。
    """
    if W._text(start) == "" or W._text(end) == "":
        return None, "没填开始或结束时间", None
    (s, ls), (e, le) = W.parse_time(start), W.parse_time(end)
    if s is None or e is None:
        return None, "开始或结束时间的写法读不出来", None
    rank = {"time": 0, "md": 1, "full": 2}
    if rank[ls] < rank[le]:
        s = _borrow(s, ls, e)
    elif rank[le] < rank[ls]:
        e = _borrow(e, le, s)
    if s is None or e is None:
        return None, "开始或结束时间的写法读不出来", None
    note = None
    if e < s and "time" in (ls, le):
        e += timedelta(days=1)
        note = "过了午夜"
    if e < s:
        return None, "结束时间早于开始时间", None
    minutes = round((e - s).total_seconds() / 60, 1)
    if minutes > C.MAX_MINUTES:
        return minutes, "超时", note
    return minutes, None, note


def _seq_numbers(cites, issues):
    """引用序号必须是正整数。没填的、填得不对的，都按行的先后接在这个回答已有的最大序号后面补上。"""
    raw = cites["序号"]
    num = pd.to_numeric(raw, errors="coerce")
    ok = num.notna() & (num >= 1) & (num < 10000) & (num == np.floor(num.fillna(0)))
    blank = raw == ""
    bad = ~ok & ~blank
    if bad.any():
        issues["引用序号不是正整数（已当作没填，按行的先后补上）"] = [
            f"{r['回答编号']} 的“{r['序号']}”" for _, r in cites[bad].iterrows()]
    if blank.any():
        issues["引用没填序号（已按行的先后补上）"] = sorted(set(cites.loc[blank, "回答编号"]))
    seq = num.where(ok)
    miss = seq.isna()
    if miss.any():
        top = seq.groupby(cites["回答编号"]).transform("max").fillna(0)
        seq[miss] = top[miss] + cites[miss].groupby("回答编号").cumcount() + 1
    return seq.astype("int64")


def merge(data_dir=C.DATA_DIR, out_dir=C.OUT_DIR, domain_map=C.DOMAIN_MAP):
    """读 data_dir 里所有记录表，合并成 answers.csv 和 citations.csv，并写一份检查报告。"""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    files = sorted(p for p in data_dir.glob("*.xlsx") if not p.name.startswith(("~$", "练习")))
    if not files:
        raise SystemExit(f"{data_dir} 里没有记录表（.xlsx）")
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

    # 先都整理成文字，下面比对重复的回答时要用
    for k in ANSWER_COLS:
        if k not in answers.columns:
            answers[k] = None
    for k in ANSWER_TEXT:
        answers[k] = answers[k].map(W._text)
    answers["平台"] = answers["平台"].map(_platform)
    answers["题号"] = answers["题号"].str.upper()
    for k in CITE_COLS:
        if k not in cites.columns:
            cites[k] = None
        cites[k] = cites[k].map(W._text)
    cites["序号"] = cites["序号"].map(lambda v: unicodedata.normalize("NFKC", v))

    no_id = answers["回答编号"] == ""
    if no_id.any():
        issues["回答没填回答编号（这几行没有用上）"] = [
            f"{r['来源文件']} 里的 {r['题号'] or '?'} {r['平台'] or '?'}" for _, r in answers[no_id].iterrows()]
        answers = answers[~no_id]
    no_aid = cites["回答编号"] == ""
    if no_aid.any():
        issues["引用没填回答编号（这几条没有用上）"] = [
            f"{r['来源文件']}：{r['链接'] or r['标题']}" for _, r in cites[no_aid].iterrows()]
        cites = cites[~no_aid]
    answers = _dedupe_answers(answers, cites, issues, notes)
    kept = answers.set_index("回答编号")["来源文件"]
    cites = cites[cites["回答编号"].map(kept).fillna(cites["来源文件"]) == cites["来源文件"]].reset_index(drop=True)

    # 回答表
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

    # 耗时只按开始、结束时间算；模板里的“耗时（分钟）”是公式，不读
    dur, t_issues, long_, night = [], {}, [], []
    for aid, s, e in zip(answers["回答编号"], answers["开始时间"], answers["结束时间"]):
        minutes, problem, note = _duration(s, e)
        dur.append(minutes)
        if problem == "超时":
            long_.append(f"{aid}（{minutes:g} 分钟）")
        elif problem:
            t_issues.setdefault(TIME_ISSUES[problem], []).append(f"{aid}（{W._text(s) or '空'} → {W._text(e) or '空'}）")
        if note:
            night.append(aid)
    issues.update(t_issues)
    if long_:
        issues[f"耗时超过 {C.MAX_MINUTES} 分钟（多半是日期或时刻填错了，请核对）"] = long_
    if night:
        notes["结束时间过了午夜（耗时按第二天算）"] = night
    answers["耗时（分钟）"] = dur
    answers["引用数"] = pd.to_numeric(answers["引用数"], errors="coerce")

    expected, plan = set(), None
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

    qtext = {}
    if questions is not None and len(questions):
        qtext = {W._text(r["题号"]).upper(): W._text(r.get("问题")) for _, r in questions.iterrows()}
    answers["领域"] = answers["题号"].map(lambda q: qmeta(q)[0])
    answers["题型"] = answers["题号"].map(lambda q: qmeta(q)[1])
    answers["问题"] = answers["题号"].map(lambda q: qtext.get(q, ""))

    bad_plat = answers[~answers["平台"].isin(C.PLATFORMS)]["回答编号"].tolist()
    if bad_plat:
        issues[f"平台不是{'、'.join(C.PLATFORMS)}之一"] = bad_plat
    no_flag = answers[~answers["是否显示引用"].isin(C.YES_NO)]["回答编号"].tolist()
    if no_flag:
        issues["“是否显示引用”没填或不是“是/否”"] = no_flag
    no_text = answers[answers["回答全文"] == ""]["回答编号"].tolist()
    if no_text:
        issues["回答全文为空"] = no_text

    # 引用表
    cites["序号"] = _seq_numbers(cites, issues)
    derived = pd.DataFrame([describe(u, dmap) for u in cites["链接"]], index=cites.index,
                           columns=["主机名", "主域名", "注册域名", "域名级（自动）", "规范网址"])
    cites = pd.concat([cites, derived], axis=1)
    cites["引用编号"] = cites["回答编号"] + "-" + cites["序号"].astype(str)
    why = cites["链接"].map(wrapper_problem)
    bad_wrap = [f"{cid}（{w}）" for cid, w in zip(cites["引用编号"], why) if w]
    if bad_wrap:
        notes["包装链接的原站参数有问题，没有按原站定级（多半是“待定”），标注时打开网页核对"] = bad_wrap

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
    if not cites["引用编号"].is_unique:     # 不该发生：序号已经是正整数，又按（回答编号, 序号）去过重
        raise RuntimeError("引用编号有重复，请把合并检查.md 和记录表交给负责分析脚本的人")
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

    lines = [f"# 合并检查（{_now()}）", "",
             f"- 读取文件：{'、'.join(f.name for f in files)}",
             f"- 回答：记录了 {len(answers)} 个" + (f"，计划 {len(expected)} 个" if expected else ""),
             f"- 引用：{len(cites)} 条，涉及 {cites['规范网址'].replace('', np.nan).nunique()} 个不同网页", ""]
    lines += _issue_lines("需要处理的问题", issues) if issues else ["没有发现需要处理的问题。", ""]
    if notes:
        lines += _issue_lines("说明", notes)
    items = {"answers.csv": _csv_writer(answers), "citations.csv": _csv_writer(cites)}
    if plan is not None:
        cols = [k for k in ["成员", "轮次", "序号", "题号", "平台", "界面", "回答编号"] if k in plan.columns]
        items["plan.csv"] = _csv_writer(plan[cols])
    items["合并检查.md"] = _text_writer("\n".join(lines))
    _write_all(out_dir, items)
    return {"answers": len(answers), "citations": len(cites), "issues": issues, "notes": notes}


# ---------- 第 2 步：补定代理评级 ----------

SUPP_GLOB = "补定_第*批_*.xlsx"
SUPP_KIND_ORDER = {"网站": 0, "账号": 1, "网页": 2}
PROXY = "域名级（最终）"          # 网站代理评级（最终）：先查对照表，查不到的用补定表


def _maps(domain_map):
    """对照表 {主域名: 等级}，和依据为“自媒体平台”的主域名。"""
    return load_domain_map(domain_map), load_account_platforms(domain_map)


def _is_account(main, reg, auto, url, maps):
    """公众号、自媒体平台和门户入驻号上的文章：代理评级按账号主体补定（手册第一步）。"""
    dmap, accts = maps
    if auto == C.BY_ACCOUNT or main in C.ACCOUNT_MAIN or reg in C.ACCOUNT_REG:
        return True
    if (main if main in dmap else reg) in accts:        # 和 auto_grade 一样，先按主域名、再按注册域名查
        return True
    prefix = C.ACCOUNT_PATHS.get(reg)
    return bool(prefix) and urlsplit(url).path.startswith(prefix)


def _supp_kind(main, reg, auto, url, link, maps):
    """要不要补定、按什么补定。返回空字符串（对照表能定，不用补）、None（链接解析不出网站，不补定也不标注），
    或补定的类型：账号（见 _is_account）、网页（原站参数有问题的包装链接）、网站（对照表查不到的网站）。"""
    if not main:
        return None
    if _is_account(main, reg, auto, url, maps):
        return "账号"
    if auto in C.GRADES:
        return ""
    if wrapper_problem(link):
        return "网页"
    return "网站"


def _account_key(main, reg, url):
    """账号补定的键。链接里带账号编号的按账号合成一行：公众号的 __biz、搜狐号文章网址末尾的账号号码、
    微博网址里的用户号码；其余平台的链接里没有账号，一篇一行。"""
    parts = urlsplit(url)
    if main == "mp.weixin.qq.com":
        biz = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "__biz" and v]
        if biz:
            return f"公众号·{biz[0]}"
    if reg == "sohu.com":
        m = re.match(r"/a/\d+_(\d+)/?$", parts.path)
        if m:
            return f"搜狐号·{m.group(1)}"
    if main == "weibo.com":
        m = re.match(r"/(?:u/)?(\d{5,})(?:/[0-9A-Za-z]+)?/?$", parts.path)
        if m:
            return f"微博·{m.group(1)}"
    return url


def _supp_key(kind, main, reg, url):
    if kind == "网站":
        return (kind, main)
    if kind == "账号":
        return (kind, _account_key(main, reg, url))
    return (kind, url)


def _batch_of(path):
    m = re.match(r"补定_第(\d+)批_", Path(path).name)
    return int(m.group(1)) if m else 0


def _load_supplements(out_dir):
    """读所有补定表，返回 dict：grades {(类型, 键): A–D 或“无法判断”}、problems、pending（还没补的行）、
    listed（列过的键）、fp（指纹）。键见 _supp_key：网站按主域名，账号按 _account_key，网页按规范网址。"""
    files = sorted(Path(out_dir).glob(SUPP_GLOB), key=lambda f: (_batch_of(f), f.name))
    empty = {"grades": {}, "problems": {}, "pending": [], "listed": set(), "fp": ""}
    if not files:
        return empty
    parts = []
    for f in files:
        df = W.read_supplement_workbook(f)
        df["来源文件"] = f.name
        parts.append(df)
    d = pd.concat(parts, ignore_index=True)
    if d.empty:
        return empty
    d["键"] = d["补定键"]
    problems = {}
    filled = d[d["代理评级"] != ""]
    bad = filled[~filled["代理评级"].isin(C.SUPP_OPTIONS)]
    if len(bad):
        problems[f"“代理评级”不是 {'、'.join(C.SUPP_OPTIONS)} 之一"] = [
            f"{r['来源文件']} 的 {r['补定编号']}（{r['代理评级']}）" for _, r in bad.iterrows()]
    ok = filled[filled["代理评级"].isin(C.SUPP_OPTIONS)]
    n_val = ok.groupby(["类型", "键"])["代理评级"].nunique()
    clash = set(n_val[n_val > 1].index)
    if clash:
        problems["同一个网站或网页补了不一样的等级（请统一）"] = sorted(
            f"{k}（{'、'.join(sorted(set(ok.loc[(ok['类型'] == t) & (ok['键'] == k), '代理评级'])))}）" for t, k in clash)
    grades = {(t, k): g for t, k, g in zip(ok["类型"], ok["键"], ok["代理评级"]) if (t, k) not in clash}
    todo = d[[(t, k) not in grades for t, k in zip(d["类型"], d["键"])]].drop_duplicates(["类型", "键"])
    return {"grades": grades, "problems": problems,
            "pending": [f"{r['来源文件']} 的 {r['补定编号']}" for _, r in todo.iterrows()],
            "listed": set(zip(d["类型"], d["键"])), "fp": _sha_frame(d[["类型", "键", "代理评级"]])}


def _proxy_table(df, maps, grades):
    """给每行（引用或网页）算网站代理评级：对照表能定的用对照表，查不到的用补定表。
    返回四列：域名级（自动）、补定类型（None 表示链接解析不出网站）、域名级（补定）、域名级（最终）。
    最终为空，表示还没补定。"""
    rows = []
    for main, reg, link, url in zip(df["主域名"], df["注册域名"], df["链接"], df["规范网址"]):
        a = auto_grade(main, reg, maps[0])
        k = _supp_kind(main, reg, a, url, link, maps)
        s = grades.get(_supp_key(k, main, reg, url), "") if k else ""
        rows.append((a, k, s, s if k else (a if k == "" else "")))
    return pd.DataFrame(rows, index=df.index, columns=["域名级（自动）", "补定类型", "域名级（补定）", PROXY])


def _supp_problem_exit(problems):
    raise SystemExit("补定表有问题，改好后重跑：\n" + "\n".join(f"- {k}：{_examples(v, 10)}" for k, v in problems.items()))


def supplement(out_dir=C.OUT_DIR, domain_map=C.DOMAIN_MAP):
    """对照表查不到等级的网站列成补定表，建模、写作与文献各补一半（10/26 定，同步清单 C-5）。

    以前各批补定表里列过的不再列；新出现的写成新的一批，旧的补定表不动，已经填的不会丢。"""
    out_dir = Path(out_dir)
    _need(out_dir / "citations.csv", "merge")
    cites = _read(out_dir / "citations.csv")
    cites = cites[cites["规范网址"] != ""].copy()
    supp = _load_supplements(out_dir)
    cites = cites.drop(columns=["域名级（自动）"]).join(_proxy_table(cites, _maps(domain_map), supp["grades"]))
    unparsed = int(cites["补定类型"].isna().sum())
    need = cites[cites["补定类型"].notna() & (cites["补定类型"] != "")].copy()
    need["键"] = [_supp_key(k, m, g, u)[1]
                 for k, m, g, u in zip(need["补定类型"], need["主域名"], need["注册域名"], need["规范网址"])]
    rows = []
    for (kind, key), g in need.groupby(["补定类型", "键"], sort=False):
        if (kind, key) in supp["listed"]:
            continue
        links = list(dict.fromkeys(g["链接"]))
        rows.append({"类型": kind, "主域名": g["主域名"].iloc[0], "注册域名": g["注册域名"].iloc[0],
                     "补定键": key, "显示来源名": _first_nonempty(g["显示来源名"]),
                     "示例标题": _first_nonempty(g["标题"]), "示例链接1": links[0],
                     "示例链接2": links[1] if len(links) > 1 else "", "示例链接3": links[2] if len(links) > 2 else "",
                     "被引次数": len(g)})
    files = list(out_dir.glob(SUPP_GLOB))
    batch = max((_batch_of(f) for f in files), default=0) + 1 if rows else None
    items, by_role = {}, {r: 0 for r in C.SUPP_ROLES}
    if rows:
        df = pd.DataFrame(rows)
        df["_o"] = df["类型"].map(SUPP_KIND_ORDER)
        df = (df.sort_values(["被引次数", "_o", "主域名", "补定键"], ascending=[False, True, True, True], kind="mergesort")
              .drop(columns="_o").reset_index(drop=True))
        df["补定编号"] = [f"{batch}-{i:03d}" for i in range(1, len(df) + 1)]
        role_of = np.array([C.SUPP_ROLES[i % 2] for i in range(len(df))])
        for role in C.SUPP_ROLES:
            sub = df[role_of == role]
            by_role[role] = len(sub)
            if len(sub):
                items[f"补定_第{batch}批_{role}.xlsx"] = (
                    lambda sub, role: lambda path: W.write_supplement_workbook(path, sub, role, batch))(sub, role)
    n_pages = cites["规范网址"].nunique()
    n_need = need["规范网址"].nunique()
    kinds = need.drop_duplicates(["补定类型", "键"])["补定类型"].value_counts()
    L = [f"# 代理评级补定（{_now()}）", "",
         f"- 被引网页 {n_pages} 个，其中 {n_need} 个要补定，合成 {int(kinds.sum())} 行：" + "、".join(
             f"{k} {kinds.get(k, 0)} 行" for k in SUPP_KIND_ORDER)
         + "（网站一个一行；公众号、搜狐号、微博同一账号一行；其余账号文章和网页一篇一行）。"]
    if rows:
        L.append(f"- 这次新列第 {batch} 批 {len(rows)} 行：" + "，".join(f"{r} {n} 行" for r, n in by_role.items())
                 + f"，文件为 {'、'.join(items)}。")
    else:
        L.append("- 没有新的要补定的网站：要补的都已经列在以前的补定表里。")
    if supp["pending"]:
        L.append(f"- 以前各批还有 {len(supp['pending'])} 行没补完或填得不对：{_examples(supp['pending'], 10)}")
    if supp["problems"]:
        L += [f"- {k}：{_examples(v, 10)}" for k, v in supp["problems"].items()]
    if unparsed:
        L.append(f"- 链接解析不出网站的引用 {unparsed} 条，不补定，也不做页面判定。")
    L += ["", "补定只看网站或账号的主体，按《GEO 标注手册（第二版）》第一步定 A–D；判断不了选“无法判断”。"
          "补定的两个人不做页面判定，补定时不问 AI。补完把文件原样交回，再运行 prepare。", ""]
    items["补定说明.md"] = _text_writer("\n".join(L))
    _write_all(out_dir, items)
    return {"batch": batch, "new": len(rows), "by_role": by_role, "pending_before": len(supp["pending"]),
            "unparsed": unparsed, "problems": supp["problems"]}


# ---------- 第 3 步：准备标注 ----------

PAGE_COLS = ["规范网址", "链接", "标题", "显示来源名", "主域名", "注册域名", "域名级（自动）", "域名级（补定）", PROXY,
             "平台", "领域", "题号", "分层", "被引次数", "页面编号", "分配给", "双人标注"]


def _first_nonempty(s):
    for v in s:
        if v:
            return v
    return ""


def _allocation_lines(pages, cites, share, seed, scope):
    n = len(pages)
    both = int((pages["分配给"] == "双方").sum())
    L = [f"# 标注分配（{_now()}）", "",
         f"- 被引网页 {scope['all']} 个，只给网站代理评级为 A、B 的 {n} 个做页面判定；"
         f"代理评级为 C、D 的 {scope['cd']} 个、补定为“{C.UNSURE}”的 {scope['unsure']} 个、"
         f"链接解析不出网站的 {scope['unparsed']} 个不标注（10/26 定，同步清单 C-10）。",
         "- 标注工作簿不显示代理评级（C-5）；页面判定冻结后，finalize 再合并代理评级、算错配。",
         f"- 网页 {n} 个，其中双人标注 {both} 个（{_pct(both / n if n else float('nan'))}）；"
         f"主标注 {int(pages['分配给'].isin(['主标注', '双方']).sum())} 个，"
         f"副标注 {int(pages['分配给'].isin(['副标注', '双方']).sum())} 个（都含双人标注的网页）。",
         f"- 双人标注按“平台×领域”分层，每层抽 {share:.0%}（四舍五入，至少 1 个），随机种子 {seed}；"
         "其余网页轮流分给两位标注员。",
         "- 同一个网页被几个平台或领域引用时，只归到第一次出现的那一层（先按轮次 R1、R2、交叉，再按回答编号、序号排序）。"
         "所以下表的“网页数”是归到这一层的网页，不是这一层的平台引用过的全部网页；最后一列是其中也被别的层引用过的网页。",
         "- 这份文件和 pages.csv 能看出哪些网页是双人标注、代理评级是多少，只给项目负责人看，不要发给标注员。", ""]
    if scope["unsure_sites"]:
        L += [f"补定为“{C.UNSURE}”、不标注的网页所在的网站：{_examples(scope['unsure_sites'])}", ""]
    if not n:
        return L + ["没有可标注的网页：没有代理评级为 A、B 的被引网页。", ""]
    multi = cites.groupby("规范网址")["分层"].nunique()
    L += ["| 分层 | 网页数 | 双人标注 | 双人比例 | 也被别的层引用 |", "|---|---|---|---|---|"]
    for s, grp in pages.groupby("分层", sort=True):
        k = int((grp["分配给"] == "双方").sum())
        L.append(f"| {s} | {len(grp)} | {k} | {_pct(k / len(grp))} | {int((grp['规范网址'].map(multi) > 1).sum())} |")
    return L + [""]


def prepare(out_dir=C.OUT_DIR, seed=C.SEED, share=C.DOUBLE_SHARE, force=False, domain_map=C.DOMAIN_MAP):
    """按网页去重，只留网站代理评级为 A、B 的网页，分层抽样做双人标注，生成两份标注工作簿。

    代理评级先查对照表，查不到的用补定表（supplement 生成）；还有没补定的网页，停下来列出。"""
    out_dir = Path(out_dir)
    _need(out_dir / "citations.csv", "merge")
    targets = {who: f"标注_{who}.xlsx" for who in ROLES}
    if any((out_dir / t).exists() for t in targets.values()) and not force:
        raise SystemExit("标注工作簿已经存在，可能已经有人在填。确实要重新生成，请加 --force（会覆盖）。")
    supp = _load_supplements(out_dir)
    if supp["problems"]:
        _supp_problem_exit(supp["problems"])
    cites = _read(out_dir / "citations.csv")
    cites = cites[cites["规范网址"] != ""].copy()
    cites["分层"] = cites["平台"] + "·" + cites["领域"]
    cites["_r"] = cites["轮次"].map(ROUND_ORDER).fillna(3)
    cites["_s"] = pd.to_numeric(cites["序号"], errors="coerce")
    cites = cites.sort_values(["_r", "回答编号", "_s"], kind="mergesort")
    base = ["规范网址", "链接", "标题", "显示来源名", "主域名", "注册域名", "平台", "领域", "题号", "分层", "被引次数"]
    if len(cites):
        g = cites.groupby("规范网址", sort=False)
        pages = g.agg(链接=("链接", "first"), 标题=("标题", _first_nonempty), 显示来源名=("显示来源名", _first_nonempty),
                      主域名=("主域名", "first"), 注册域名=("注册域名", "first"), 平台=("平台", "first"),
                      领域=("领域", "first"), 题号=("题号", "first"), 分层=("分层", "first"),
                      被引次数=("引用编号", "size")).reset_index()
    else:
        pages = pd.DataFrame(columns=base)
    pages = pages.join(_proxy_table(pages, _maps(domain_map), supp["grades"]))
    missing = pages[pages["补定类型"].notna() & (pages[PROXY] == "")]
    if len(missing):
        keys = {_supp_key(k, m, g, u)
                for k, m, g, u in zip(missing["补定类型"], missing["主域名"], missing["注册域名"], missing["规范网址"])}
        unlisted = [k for k in keys if k not in supp["listed"]]
        msg = [f"有 {len(missing)} 个网页的网站代理评级还没定下来（{len(keys)} 个网站或网页），不能生成标注工作簿。"]
        if unlisted:
            msg.append(f"其中 {len(unlisted)} 个还没列进补定表：先运行 supplement，把新的补定表发给建模、写作与文献。")
        if len(keys) > len(unlisted):
            msg.append(f"已经列进补定表、还没补完的：{_examples(supp['pending'], 10)}")
        raise SystemExit("\n".join(msg))
    proxy = pages[PROXY]
    scope = {"all": len(pages), "cd": int(proxy.isin(["C", "D"]).sum()), "unsure": int((proxy == C.UNSURE).sum()),
             "unparsed": int(pages["补定类型"].isna().sum()),
             "unsure_sites": sorted(set(pages.loc[proxy == C.UNSURE, "主域名"]))}
    pages = pages[proxy.isin(C.HIGH)].reset_index(drop=True)
    pages["页面编号"] = [f"P{i:04d}" for i in range(1, len(pages) + 1)]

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
            assign[pid] = ROLES[turn % 2]
            turn += 1
    pages["分配给"] = pages["页面编号"].map(assign)
    pages["双人标注"] = np.where(pages["分配给"] == "双方", "是", "否")
    pages = pages[PAGE_COLS]

    # 标注工作簿里不显示哪些网页是双人标注，也不显示代理评级
    items = {"pages.csv": _csv_writer(pages)}
    for who, name in targets.items():
        sub = pages[pages["分配给"].isin([who, "双方"])].sort_values(["注册域名", "主域名", "页面编号"])
        items[name] = (lambda sub, who: lambda path: W.write_annotation_workbook(path, sub, who))(sub, who)
    items["标注分配.md"] = _text_writer("\n".join(_allocation_lines(pages, cites, share, seed, scope)))
    _write_all(out_dir, items)
    return {"pages": len(pages), "double": int((pages["分配给"] == "双方").sum()),
            "主标注": int(pages["分配给"].isin(["主标注", "双方"]).sum()),
            "副标注": int(pages["分配给"].isin(["副标注", "双方"]).sum()), "scope": scope}


# ---------- 读标注、查标注 ----------

NO_GRADE = "（不定级）"
LABELS = W.ADJ_LABELS                 # 页面能否打开、内容类型、页面判定
GRADE = W.GRADE
OTHER = [c for c in W.ANNOT_INPUT if c not in LABELS]       # 付费信号、标注人、备注：不比对，不裁决
FP_COLS = ["页面编号", "链接"] + [c for c in W.ANNOT_INPUT if c not in ("标注人", "备注")]
UNRESOLVED = "未裁决"


def _label_errors(lab):
    """查一组标签填得对不对，返回 [(问题, 填的值)]。lab 要有三项标签；带付费信号的，也一起查。"""
    o, t, g = lab["页面能否打开"], lab["内容类型"], lab[GRADE]
    errs = []
    if o not in C.YES_NO:
        errs.append(("“页面能否打开”没填或不是“是”“否”", o))
    if t not in C.CONTENT_TYPES:
        errs.append(("“内容类型”没填或不在选项里", t))
    if g not in C.GRADES and not (g == "" and t == C.OTHER_TYPE):
        errs.append((f"“{GRADE}”没填或不是 A–D（只有“{C.OTHER_TYPE}”可以空着）", g))
    if o == "否" and (t != C.OTHER_TYPE or g):
        errs.append((f"页面打不开，内容类型却不是“{C.OTHER_TYPE}”，或者填了{GRADE}", " / ".join(v for v in (t, g) if v)))
    for k in C.SIGNALS:
        if k in lab and lab[k] not in ("", *C.YES_NO):
            errs.append((f"“{k}”只能填“是”“否”或空着", lab[k]))
    return errs


def _label_problems(df, pages, who):
    """一位标注员该标的网页有没有标完、填的是不是选项里的值。返回 {问题: [页面编号（填的值）]}。"""
    todo = pages.loc[pages["分配给"].isin([who, "双方"]), ["页面编号", "链接"]]
    probs = {}

    def add(title, pid, value=""):
        probs.setdefault(title, []).append(f"{pid}（{value}）" if value else pid)

    mine = df[df["页面编号"].isin(set(todo["页面编号"]))]
    counts = mine["页面编号"].value_counts()
    first = mine.drop_duplicates("页面编号").set_index("页面编号")
    for pid, link in zip(todo["页面编号"], todo["链接"]):
        if pid not in first.index:
            add("工作簿里找不到这个网页（行被删掉了）", pid)
            continue
        r = first.loc[pid]
        if counts[pid] > 1:
            add("同一个页面编号有不止一行", pid)
        if r["链接"] != link:
            add("链接和页面编号对不上（多半是排序时只选了几列）", pid)
        if all(r[f] == "" for f in LABELS):
            add("还没标", pid)
            continue
        for title, value in _label_errors(r):
            add(title, pid, value)
    return probs


def _read_raw_annotations(out_dir):
    """两份标注工作簿的原始内容（不去重）；缺一份就返回 None。"""
    paths = [Path(out_dir) / f"标注_{who}.xlsx" for who in ROLES]
    if not all(p.exists() for p in paths):
        return None
    return [W.read_annotation_workbook(p) for p in paths]


def _load_annotations(out_dir, pages):
    """读两份标注工作簿并检查，有问题就停下并列出来。返回 (原始内容, 主标注, 副标注)，后两个按页面编号去重。"""
    raw = _read_raw_annotations(out_dir)
    if raw is None:
        raise SystemExit("找不到标注工作簿，请先运行 prepare")
    lines = []
    for who, df in zip(ROLES, raw):
        for title, items in _label_problems(df, pages, who).items():
            lines.append(f"- {who}：{title}（{len(items)} 个）：{_examples(items, 10)}")
    if lines:
        raise SystemExit("标注还没完成或有填错的地方，改好后重跑：\n" + "\n".join(lines))
    a, b = (df.drop_duplicates("页面编号").reset_index(drop=True) for df in raw)
    return raw, a, b


def _double_fp(raw, pages):
    """双人标注网页三项标签的指纹：kappa 记下，finalize、report 核对。"""
    ids = set(pages.loc[pages["分配给"] == "双方", "页面编号"])
    parts = [_sha_frame(df[df["页面编号"].isin(ids)].drop_duplicates("页面编号")[["页面编号"] + LABELS])
             for df in raw]
    return _sha("|".join(parts).encode())


def _stale_kappa(out_dir, pages=None, raw=None):
    """kappa.json 过期的原因；没过期返回空字符串。"""
    out_dir = Path(out_dir)
    saved = json.loads((out_dir / "kappa.json").read_text(encoding="utf-8")).get("inputs", {})
    if saved.get("pages.csv") != _sha_file(out_dir / "pages.csv"):
        return "算一致性之后重新生成过标注工作簿（pages.csv 变了）"
    raw = raw if raw is not None else _read_raw_annotations(out_dir)
    if raw is None:
        return "找不到标注工作簿"
    pages = pages if pages is not None else _read(out_dir / "pages.csv")
    if saved.get("双人标注") != _double_fp(raw, pages):
        return "算一致性之后，双人标注的网页改过标注"
    return ""


# ---------- 第 4 步：一致性与裁决表 ----------

ADJ_FILL = [f"裁决·{f}" for f in LABELS] + ["裁决理由", "裁决人"]
ADJ_BASIS = ["链接"] + [f"{who}·{f}" for who in ROLES for f in LABELS]


def _kappa_decision(ks):
    ks = [k for k in ks if not _nan(k)]
    if not ks:
        return "算不出 κ（双人标注的网页太少，或两人都标成了同一类）：扩大双人标注样本后再看"
    k = min(ks)
    if k >= C.KAPPA_GOOD:
        return "不低于 0.7：规则直接使用"
    if k >= C.KAPPA_OK:
        return "0.6–0.7：按分歧修订规则后使用"
    return "低于 0.6：重写规则，换一批样本重测一致性"


def _carry_adjudication(path, rows):
    """沿用旧裁决表里已经填的裁决：只在链接和两人的三项标注都没变时沿用。返回 (新表, 没沿用的页面编号)。"""
    if not path.exists():
        return rows, []
    old = W.read_adjudication_workbook(path)
    old = old[old["页面编号"] != ""].drop_duplicates("页面编号").set_index("页面编号")
    dropped = []
    for i, r in rows.iterrows():
        pid = r["页面编号"]
        if pid not in old.index:
            continue
        o = old.loc[pid]
        prefill = {f: o[f"主标注·{f}"] if o[f"主标注·{f}"] == o[f"副标注·{f}"] else "" for f in LABELS}
        touched = bool(o["裁决理由"] or o["裁决人"]) or any(o[f"裁决·{f}"] != prefill[f] for f in LABELS)
        if not touched:              # 负责人还没动过这一行
            continue
        if all(o[c] == r[c] for c in ADJ_BASIS):
            for c in ADJ_FILL:
                rows.at[i, c] = o[c]
        else:
            dropped.append(pid)
    return rows, dropped


def _opened(o, t, g):
    return not (o == "否" or (t == C.OTHER_TYPE and g == ""))


def _mismatch_agreement(m):
    """双人标注网页上错配类的一致情况（同步清单 I-16）：两人各自的页面判定和合并进来的代理评级比，
    宽口径下两人都判为错配、只有一人判为错配的网页数，以及两人各自的错配判出率。只用来解读 κ。"""
    fa, fb = [], []
    for _, r in m.iterrows():
        fa.append(mismatch_flags(r[PROXY], r[GRADE + "_主"], _opened(r["页面能否打开_主"], r["内容类型_主"], r[GRADE + "_主"]))[1])
        fb.append(mismatch_flags(r[PROXY], r[GRADE + "_副"], _opened(r["页面能否打开_副"], r["内容类型_副"], r[GRADE + "_副"]))[1])
    both = [(x, y) for x, y in zip(fa, fb) if x is not None and y is not None]
    n = len(both)
    return {"mis_n": n, "mis_both": sum(1 for x, y in both if x and y),
            "mis_one": sum(1 for x, y in both if x != y),
            "mis_rate_a": (sum(x for x, _ in both) / n) if n else None,
            "mis_rate_b": (sum(y for _, y in both) / n) if n else None}


def kappa(out_dir=C.OUT_DIR):
    """读两份标注工作簿，算双人标注样本的一致性，把分歧写进裁决表。"""
    out_dir = Path(out_dir)
    _need(out_dir / "pages.csv", "prepare")
    pages = _read(out_dir / "pages.csv")
    raw, a, b = _load_annotations(out_dir, pages)

    sample = pages[pages["分配给"] == "双方"][["页面编号", "链接", "标题", "主域名", PROXY]]
    m = (sample.merge(a[["页面编号"] + LABELS], on="页面编号")
         .merge(b[["页面编号"] + LABELS], on="页面编号", suffixes=("_主", "_副")))
    ga = m[GRADE + "_主"].replace("", NO_GRADE)
    gb = m[GRADE + "_副"].replace("", NO_GRADE)
    res = {"n": len(m),
           "kappa_type": M.cohen_kappa(m["内容类型_主"], m["内容类型_副"]),
           "kappa_grade": M.cohen_kappa(ga, gb),
           "agree_type": M.agreement(m["内容类型_主"], m["内容类型_副"]),
           "agree_grade": M.agreement(ga, gb),
           "agree_open": M.agreement(m["页面能否打开_主"], m["页面能否打开_副"])}
    res["decision"] = _kappa_decision([res["kappa_type"], res["kappa_grade"]])
    res.update(_mismatch_agreement(m))

    differs = np.zeros(len(m), dtype=bool)
    for f in LABELS:
        differs |= (m[f + "_主"] != m[f + "_副"]).to_numpy()
    dis = m[differs]
    rows = pd.DataFrame({k: dis[k] for k in ["页面编号", "链接", "标题", "主域名"]})
    for f in LABELS:
        rows[f"主标注·{f}"] = dis[f + "_主"]
        rows[f"副标注·{f}"] = dis[f + "_副"]
        rows[f"裁决·{f}"] = np.where(dis[f + "_主"] == dis[f + "_副"], dis[f + "_主"], "")
    rows["裁决理由"], rows["裁决人"] = "", ""
    rows, dropped = _carry_adjudication(out_dir / "裁决.xlsx", rows.reset_index(drop=True))
    res["disagreements"] = len(rows)
    res["dropped"] = dropped
    res["inputs"] = {"pages.csv": _sha_file(out_dir / "pages.csv"), "双人标注": _double_fp(raw, pages)}

    lines = [f"# 双人标注一致性（{_now()}）", "",
             f"- 双人标注的网页：{res['n']} 个",
             f"- 内容类型：κ = {_num(res['kappa_type'])}，一致率 {_pct(res['agree_type'])}",
             f"- {GRADE}：κ = {_num(res['kappa_grade'])}，一致率 {_pct(res['agree_grade'])}",
             f"- 页面能否打开：一致率 {_pct(res['agree_open'])}",
             f"- 结论（按两个 κ 中较低的一个）：{res['decision']}",
             _mismatch_line(res),
             f"- 三项中至少一项有分歧的网页 {len(rows)} 个，已写入裁决.xlsx，请项目负责人裁决。"]
    if res["n"] and (_nan(res["kappa_type"]) or _nan(res["kappa_grade"])):
        lines.append("- κ 显示“—”的，是两人把所有网页都标成了同一类：这时 κ 的公式是 0/0，没有定义，只看一致率；"
                     "这一项的一致性要等样本里出现不同的类别才能检验。")
    if dropped:
        lines += ["", "## 没有沿用的裁决", "",
                  f"这些网页的链接或两人的标注在上次生成裁决表之后改过，原来填的裁决没有沿用，请重新裁决：{_examples(dropped)}"]
    clean = {k: (None if _nan(v) else v) for k, v in res.items()}
    _write_all(out_dir, {"裁决.xlsx": lambda path: W.write_adjudication_workbook(path, rows),
                         "一致性.md": _text_writer("\n".join(lines) + "\n"),
                         "kappa.json": _json_writer(clean)})
    return res


def _mismatch_line(k):
    if not k.get("mis_n"):
        return "- 错配类的一致情况：两人都给了页面判定的双标网页还没有，算不出。"
    return (f"- 错配类的一致情况（宽口径，标注员看不到的代理评级在这里才合并进来）：两人都给了页面判定的 {k['mis_n']} 个网页里，"
            f"两人都判为错配 {k['mis_both']} 个，只有一人判为错配 {k['mis_one']} 个；"
            f"错配判出率主标注 {_pct(k['mis_rate_a'])}、副标注 {_pct(k['mis_rate_b'])}。"
            "错配是少数类时 κ 可能偏低，这几项帮助解读 κ，决策阈值不变。")


# ---------- 第 5 步：定稿标签 ----------

ADOPT_FILL = W.ADOPT_FILL
INPUT_NAMES = {"answers.csv": "重新合并过记录表", "citations.csv": "重新合并过记录表",
               "pages.csv": "重新生成过标注工作簿", "domain_map.csv": "改过域名对照表",
               "补定": "改过补定表", "标注": "改过标注工作簿", "裁决": "改过裁决表"}


def mismatch_flags(domain, grade, opened=True):
    """一个网页是否评级错配，返回 (严格口径, 宽口径)：1 是，0 不是，None 判断不了（不计入分母）。

    严格口径：网站代理评级 A，页面判定 C 或 D。宽口径：代理评级 A 或 B，页面判定低于代理评级。
    严格口径一定也算宽口径（10/26 定，同步清单 C-1）。代理评级 C、D 记 0（这些网页不做页面判定）。
    页面打不开、没有页面判定、代理评级不是 A–D 的，两种口径都记为判断不了。
    """
    if not opened or domain not in C.GRADES or grade not in C.GRADES:
        return None, None
    strict = int(domain == "A" and grade in ("C", "D"))
    broad = int(domain in C.HIGH and C.GRADES.index(grade) > C.GRADES.index(domain))
    return strict, broad


def _final_labels(pid, who, ra, rb, adj):
    """一个网页的三项最终标签。返回 (标签, 来源, 问题)：问题为 None 表示没问题，UNRESOLVED 表示裁决还没填完，
    否则是 [(问题, 填的值)]。单人标注和两人一致的标签，读标注时已经查过。"""
    if who != "双方":
        src = ra if who == "主标注" else rb
        return {f: src[f] for f in LABELS}, "单人", None
    if all(ra[f] == rb[f] for f in LABELS):
        return {f: ra[f] for f in LABELS}, "双人一致", None
    if pid not in adj.index:
        return None, "裁决", UNRESOLVED
    r = adj.loc[pid]
    lab = {f: r[f"裁决·{f}"] for f in LABELS}       # 两人一致的项预填过
    # 空着算没裁决完：页面能否打开、内容类型必填；页面判定只有“无法打开或其他”可以空着
    undecided = (lab["页面能否打开"] == "" or lab["内容类型"] == ""
                 or (lab[GRADE] == "" and lab["内容类型"] != C.OTHER_TYPE))
    if undecided:
        return None, "裁决", UNRESOLVED
    errs = _label_errors(lab)
    return (None, "裁决", errs) if errs else (lab, "裁决", None)


def _annotation_fp(raw):
    return _sha("|".join(_sha_frame(df[FP_COLS]) for df in raw).encode())


def _adjudication_fp(out_dir):
    path = Path(out_dir) / "裁决.xlsx"
    if not path.exists():
        return ""
    df = W.read_adjudication_workbook(path)
    return _sha_frame(df[["页面编号"] + [f"裁决·{f}" for f in LABELS]])


def _final_inputs(out_dir, domain_map, raw=None):
    """finalize 用到的全部输入的指纹。"""
    out_dir = Path(out_dir)
    raw = raw if raw is not None else _read_raw_annotations(out_dir)
    return {"answers.csv": _sha_file(out_dir / "answers.csv"), "citations.csv": _sha_file(out_dir / "citations.csv"),
            "pages.csv": _sha_file(out_dir / "pages.csv"), "domain_map.csv": _sha_file(domain_map),
            "补定": _load_supplements(out_dir)["fp"],
            "标注": _annotation_fp(raw) if raw else "", "裁决": _adjudication_fp(out_dir)}


def _stale_final(out_dir, domain_map):
    """定稿结果过期的原因；没过期返回空字符串。"""
    fj = Path(out_dir) / "finalize.json"
    if not fj.exists():
        return "找不到 finalize.json"
    saved = json.loads(fj.read_text(encoding="utf-8")).get("inputs", {})
    now = _final_inputs(out_dir, domain_map)
    changed = list(dict.fromkeys(INPUT_NAMES[k] for k in now if saved.get(k) != now[k]))
    return ("定稿之后" + "、".join(changed)) if changed else ""


def _same_text(x, y):
    norm = lambda s: "\n".join(line.rstrip() for line in str(s).replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    return norm(x).strip() == norm(y).strip()


def _carry_adoption(path, rows):
    """沿用旧采纳判定表里已经填的判定：只在链接和回答全文都没变时沿用。返回 (新表, 没沿用的判定编号)。"""
    if not path.exists():
        return rows, []
    old = W.read_adoption_workbook(path)
    old = old[old["判定编号"] != ""].drop_duplicates("判定编号").set_index("判定编号")
    dropped = []
    for i, r in rows.iterrows():
        key = r["判定编号"]
        if key not in old.index:
            continue
        o = old.loc[key]
        if not any(o[c] for c in ADOPT_FILL):
            continue
        if o["链接"] == r["链接"] and _same_text(o["回答全文"], r["回答全文"]):
            for c in ADOPT_FILL:
                rows.at[i, c] = o[c]
        else:
            dropped.append(key)
    return rows, dropped


def _adoption_rows(cf, answers):
    """错配网页在每个回答里的一行：同一回答多次引用同一网页，合成一行，记下它的引用序号。"""
    s = pd.to_numeric(cf["错配（严格口径）"], errors="coerce") == 1
    w = pd.to_numeric(cf["错配（宽口径）"], errors="coerce") == 1
    hit = cf[s | w].copy()
    hit["_strict"] = s[hit.index]
    hit["_seq"] = pd.to_numeric(hit["序号"], errors="coerce")
    hit = hit.sort_values(["回答编号", "页面编号", "_seq"], kind="mergesort")
    rows = []
    for (aid, pid), g in hit.groupby(["回答编号", "页面编号"], sort=False):
        rows.append({"判定编号": f"{aid}-{pid}", "回答编号": aid, "平台": g["平台"].iloc[0], "题号": g["题号"].iloc[0],
                     "问题": answers["问题"].get(aid, ""), "页面编号": pid, "页面标题": g["标题"].iloc[0],
                     "链接": g["链接"].iloc[0], "错配口径": "严格、宽" if g["_strict"].any() else "宽",
                     "引用序号": "、".join(str(int(x)) for x in g["_seq"].dropna()),
                     "回答全文": answers["回答全文"].get(aid, "")})
    rows = pd.DataFrame(rows, columns=[c for c in W.ADOPT_COLS if c not in ADOPT_FILL])
    for c in ADOPT_FILL:
        rows[c] = ""
    return rows


def finalize(out_dir=C.OUT_DIR, domain_map=C.DOMAIN_MAP):
    """合并标注和裁决，再合并网站代理评级，算出每个网页的错配，生成采纳判定表。"""
    out_dir = Path(out_dir)
    _need(out_dir / "kappa.json", "kappa")
    pages = _read(out_dir / "pages.csv")
    raw, a, b = _load_annotations(out_dir, pages)
    why = _stale_kappa(out_dir, pages, raw)
    if why:
        raise SystemExit(f"{why}，请先重跑 kappa（标注没变的网页，已经填的裁决会沿用）")
    supp = _load_supplements(out_dir)
    if supp["problems"]:
        _supp_problem_exit(supp["problems"])
    inputs = _final_inputs(out_dir, domain_map, raw)
    a, b = a.set_index("页面编号"), b.set_index("页面编号")
    adj_path = out_dir / "裁决.xlsx"
    adj = W.read_adjudication_workbook(adj_path) if adj_path.exists() else pd.DataFrame(columns=W.ADJ_COLS)
    adj = adj[adj["页面编号"] != ""].drop_duplicates("页面编号").set_index("页面编号")
    maps = _maps(domain_map)

    out, unresolved, invalid = [], [], {}
    for _, p in pages.iterrows():
        pid, who = p["页面编号"], p["分配给"]
        ra = a.loc[pid] if pid in a.index else None
        rb = b.loc[pid] if pid in b.index else None
        lab, how, prob = _final_labels(pid, who, ra, rb, adj)
        if prob == UNRESOLVED:
            unresolved.append(pid)
            continue
        if prob:
            for title, value in prob:
                invalid.setdefault(title, []).append(f"{pid}（{value}）" if value else pid)
            continue
        src = ra if who != "副标注" else rb
        row = {"页面编号": pid, **lab, "标签来源": how}
        for f in OTHER:
            v = src[f]
            if not v and who == "双方":
                v = rb[f]
            row[f] = v
        out.append(row)
    if unresolved or invalid:
        msg = []
        if unresolved:
            msg.append(f"裁决.xlsx 还有 {len(unresolved)} 个网页没裁决完：{_examples(unresolved, 10)}")
        msg += [f"裁决.xlsx 里{t}：{_examples(v, 10)}" for t, v in invalid.items()]
        raise SystemExit("\n".join(msg))

    labels = pd.DataFrame(out, columns=["页面编号", *LABELS, "标签来源", *OTHER])
    before = pages.set_index("页面编号")[PROXY]
    final = pages.drop(columns=["域名级（自动）", "域名级（补定）", PROXY]).merge(labels, on="页面编号")
    final = final.join(_proxy_table(final, maps, supp["grades"]).drop(columns="补定类型"))
    changed = final[final[PROXY] != final["页面编号"].map(before)]
    opened = [_opened(o, t, g) for o, t, g in zip(final["页面能否打开"], final["内容类型"], final[GRADE])]
    flags = [mismatch_flags(d, g, o) for d, g, o in zip(final[PROXY], final[GRADE], opened)]
    final["错配（严格口径）"] = pd.array([f[0] for f in flags], dtype="Int64")
    final["错配（宽口径）"] = pd.array([f[1] for f in flags], dtype="Int64")

    cites = _read(out_dir / "citations.csv")
    cpx = _proxy_table(cites, maps, supp["grades"])
    cites = cites.drop(columns=["域名级（自动）"]).join(cpx.drop(columns="补定类型"))
    keep = ["规范网址", "页面编号", "页面能否打开", "内容类型", GRADE, *C.SIGNALS, "错配（严格口径）", "错配（宽口径）"]
    cf = cites.merge(final[keep], on="规范网址", how="left")

    answers = _read(out_dir / "answers.csv").set_index("回答编号")
    rows = _adoption_rows(cf, answers)
    rows, adopt_dropped = _carry_adoption(out_dir / "采纳判定.xlsx", rows)

    # 定稿检查：不挡流程，但要人看一眼
    n_src = final["标签来源"].value_counts()
    L = [f"# 定稿检查（{_now()}）", "",
         f"- 网页 {len(final)} 个：单人标注 {n_src.get('单人', 0)}，双人一致 {n_src.get('双人一致', 0)}，"
         f"裁决 {n_src.get('裁决', 0)}",
         f"- 严格口径错配 {int((final['错配（严格口径）'] == 1).sum())} 个网页，"
         f"宽口径错配 {int((final['错配（宽口径）'] == 1).sum())} 个网页；"
         f"采纳判定表 {len(rows)} 行（一行一个“回答 × 错配网页”）", ""]
    if len(changed):
        L += ["## prepare 之后代理评级变了的网页", "",
              "多半是改过域名对照表或补定表。错配按现在的代理评级算；变成 C、D 或“无法判断”的网页不再计入。", ""]
        L += [f"- {p}（{d}）：{before.get(p, '')} → {g or '空'}" for p, d, g in
              zip(changed["页面编号"], changed["主域名"], changed[PROXY])] + [""]
    pending = final[~final[PROXY].isin(C.GRADES)]
    if len(pending):
        L += ["## 代理评级没有定下来的网页（不计入错配分析）", "",
              "这些网页现在的代理评级不是 A–D：对照表改过以后查不到了，或补定为“无法判断”。补进对照表或补定表后再运行 finalize。", ""]
        L += [f"- {d}：{n} 个网页" for d, n in pending.groupby("主域名").size().sort_values(ascending=False).items()] + [""]
    # 网页不在 pages.csv 里、又不是已知不用标的（代理评级 C、D、无法判断，或链接解析不出网站）
    outside = cf[PROXY].isin(["C", "D", C.UNSURE]) | cpx["补定类型"].isna().to_numpy()
    uncovered = cf[(cf["规范网址"] != "") & cf["页面编号"].isna() & ~outside]
    if len(uncovered):
        L += ["## 不在标注范围内的引用", "",
              f"有 {len(uncovered)} 条引用的网页不在 pages.csv 里，代理评级是 A、B 或还没补定（多半是 prepare 之后又重新合并过，"
              f"有了新链接）。它们没有标注，不计入错配分析：{_examples(uncovered['引用编号'], 10)}", ""]
    if adopt_dropped:
        L += ["## 没有沿用的采纳判定", "",
              f"这些行的链接或回答全文在上次判定之后改过，原来的判定没有沿用，请重新判定：{_examples(adopt_dropped)}", ""]
    _write_all(out_dir, {"pages_final.csv": _csv_writer(final), "citations_final.csv": _csv_writer(cf),
                         "采纳判定.xlsx": lambda path: W.write_adoption_workbook(path, rows),
                         "定稿检查.md": _text_writer("\n".join(L)),
                         "finalize.json": _json_writer({"time": _now(), "inputs": inputs})})
    return {"pages": len(final), "strict_pages": int((final["错配（严格口径）"] == 1).sum()),
            "broad_pages": int((final["错配（宽口径）"] == 1).sum()), "adoption_rows": len(rows),
            "pending_domain": len(pending), "uncovered_citations": len(uncovered),
            "adoption_dropped": len(adopt_dropped), "proxy_changed": len(changed)}


# ---------- 第 6 步：报告 ----------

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


def _ci_text(p, lo, hi, n_q):
    """置信区间的写法。所有题的取值都一样（或只有一道题）时，按题重抽样的区间退化成一个点，
    这时标“退化”，比例为 0 或 1 的再按 3/n 法则（n 为题数）粗估另一端。"""
    if _nan(lo):
        return "—", False
    if lo == hi:
        if p == 0 and n_q:
            return f"退化（上界约 {_pct(min(1.0, 3 / n_q))}）", True
        if p == 1 and n_q:
            return f"退化（下界约 {_pct(max(0.0, 1 - 3 / n_q))}）", True
        return "退化", True
    return f"{_pct(lo)}–{_pct(hi)}", False


def _adoption_lines(ad):
    """采纳判定的几行文字：三项分别报，比例只在判了“是”“否”的里算，“无法判断”另给上下界，“不适用”不进分母。"""
    if not len(ad):
        return ["- 采纳判定：没有错配网页，不需要判定。"]
    L = [f"- 采纳判定：{len(ad)} 个“回答 × 错配网页”。"]
    bad = []
    for item in C.ADOPT_ITEMS:
        v = ad[item]
        yes, no, unk, na = (int((v == x).sum()) for x in C.ADOPT_OPTIONS)
        pending = int((v == "").sum())
        bad += [f"{k}（{item}：{x}）" for k, x in zip(ad["判定编号"], v) if x and x not in C.ADOPT_OPTIONS]
        line = (f"- {item}：是 {yes}，否 {no}，{C.UNSURE} {unk}，不适用 {na}"
                + (f"，还有 {pending} 个没判" if pending else ""))
        if yes + no:
            line += f"；判了是或否的 {yes + no} 个里，“是”占 {_pct(yes / (yes + no))}"
            if unk:
                d = yes + no + unk
                line += f"（把“{C.UNSURE}”全算否、全算是：{_pct(yes / d)}–{_pct((yes + unk) / d)}）"
        L.append(line + "。")
    if bad:
        L.append(f"- 另有 {len(bad)} 处填的不是选项里的值，没有计入：{_examples(bad, 10)}")
    L.append("- 这里只看错配网页。引用不等于采纳；回答里出现与某页一致的内容，也不说明信息来自该页。")
    return L


def _planning_p(p, n):
    """规划用的错配比例和说明。p 为 0 或 1 时公式用不了，按 3/n 法则取单侧 95% 界；n 太小、3/n 不低于 0.5 时，
    取最保守的 p = 0.5（这时 p(1−p) 最大）。"""
    if 0 < p < 1:
        return p, None
    u = 3 / n
    if p == 0:
        if u < 0.5:
            return u, f"第 1 轮没有发现宽口径错配，公式用不了 p = 0；按 3/n 法则取单侧 95% 上限 p = {_pct(u)} 作为规划值。"
        return 0.5, f"第 1 轮没有发现宽口径错配，但只有 {n} 条，3/n 法则给出的上限超过 50%；按最保守的 p = 50% 规划。"
    if u < 0.5:
        return 1 - u, (f"第 1 轮的 A/B 引用全部错配，公式用不了 p = 1；按 3/n 法则取单侧 95% 下限 p = {_pct(1 - u)} "
                       "作为规划值。")
    return 0.5, f"第 1 轮的 A/B 引用全部错配，但只有 {n} 条，3/n 法则给出的下限低于 50%；按最保守的 p = 50% 规划。"


def _sample_size_lines(r1, n_q):
    """正式实验样本量的几行文字。r1 是第 1 轮网页版、宽口径能判断的 A/B 引用；n_q 是第 1 轮网页版完成的题数，
    没有 A/B 引用的题也算在内，是每题条数 m 的分母。"""
    n = len(r1)
    if not n or not n_q:
        return ["第 1 轮网页版没有已标注的 A/B 引用，暂时算不出。"]
    p_obs = float(r1["错配（宽口径）"].mean())
    m = n / n_q
    rho = M.icc_binary(r1, "题号", "错配（宽口径）")
    L = [f"按第 1 轮网页版估计：完成 {n_q} 道题，能判断错配的 A/B 引用 {n} 条，每题 m = {_num(m, 1)} 条"
         f"（{len(C.PLATFORMS)} 个平台合计，没有 A/B 引用的题也算在分母里）；宽口径错配 p = {_pct(p_obs)}，"
         f"题内相关 ρ = {_num(rho)}。"]
    p, why = _planning_p(p_obs, n)
    if why:
        L.append(why)
    if _nan(rho):
        L.append("ρ 算不出（有 A/B 引用的题不到 2 道、每题只有 1 条，或者取值全都一样），下面暂按 ρ = 0 计算，"
                 "得到的是所需题数的下限；正式实验开始前用更多数据重算。")
        rho = 0.0
    L.append("")
    for d in C.MARGINS:
        s = M.sample_size(p, d, m, rho, z=C.Z)
        L.append(f"- 置信区间半宽 {d * 100:.0f} 个百分点：需要约 {s['n']} 条 A/B 引用"
                 f"（DEFF = {s['deff']:.2f}），约 {s['questions']} 道题")
    L.append("- 正式阶段平台数变化时，每题条数 m 按平台数等比例调整后再算。")
    return L


def report(out_dir=C.OUT_DIR, b=C.BOOTSTRAP_B, seed=C.SEED, note=None, domain_map=C.DOMAIN_MAP):
    """生成《预实验分析报告》。标注没定稿或定稿结果过期时，只出不依赖标注的部分。note 是写在报告开头的提示。"""
    out_dir = Path(out_dir)
    _need(out_dir / "answers.csv", "merge")
    answers = _read(out_dir / "answers.csv")
    warn = []
    final_path = out_dir / "citations_final.csv"
    labeled = stale = False
    if final_path.exists():
        why = _stale_final(out_dir, domain_map)
        if why:
            stale = True
            warn.append(f"定稿结果已经过期（{why}），这次报告不含第 4、5 部分。请重跑 finalize"
                        "（它提示要先重跑 kappa 的，先重跑 kappa），再出报告。")
        else:
            labeled = True
    kinfo = None
    if (out_dir / "kappa.json").exists() and (out_dir / "pages.csv").exists():
        why = _stale_kappa(out_dir)
        if why:
            warn.append(f"一致性结果已经过期（{why}），这次报告不含一致性；请重跑 kappa。")
        else:
            kinfo = json.loads((out_dir / "kappa.json").read_text(encoding="utf-8"))
    cites = _read(final_path if labeled else out_dir / "citations.csv")
    cites = cites[cites["链接"] != ""]
    decisions = []
    L = [f"# 预实验分析报告（{_now()} 自动生成）", ""]
    if note:
        L += [f"> {note}", ""]
    for w in warn:
        L += [f"> 注意：{w}", ""]
    gap = "" if labeled else ("定稿结果已经过期，第 4、5 部分暂缺。" if stale else "标注还没定稿，第 4、5 部分暂缺。")
    L += [f"回答 {len(answers)} 个，引用 {len(cites)} 条，涉及 {cites['规范网址'].nunique()} 个不同网页。" + gap, ""]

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
    two = pairs[pairs["类型"] == "两轮"]
    med_two = _median(two["J"])
    if math.isnan(med_two):
        rule = "两轮数据不足，算不出"
    elif med_two >= C.JACCARD_HIGH:
        rule = "中位数不低于 0.6：正式实验测 2 轮"
    elif med_two < C.JACCARD_LOW:
        rule = "中位数低于 0.4：正式实验至少测 3 轮，分散在不同日期"
    else:
        rule = "介于 0.4 和 0.6 之间：正式实验测 3 轮（10/22 补定）"
    decisions.append(("两轮重合度", _num(med_two), rule))
    cross = pairs[pairs["类型"] == "交叉核对"]
    same_cells = two.merge(cross[["题号", "平台"]].drop_duplicates(), on=["题号", "平台"])
    med_cross, med_same = _median(cross["J"]), _median(same_cells["J"])
    if math.isnan(med_cross) or math.isnan(med_same):
        rule_acc = "数据不足"
    elif med_same - med_cross >= C.ACCOUNT_GAP - 1e-9:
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
          "| 配对 | 配对数 | Jaccard 中位数 | " + " | ".join(C.PLATFORMS) + " |",
          "|---|---|---|" + "---|" * len(C.PLATFORMS)]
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
          f"- 自动分级覆盖率（引用里网站代理评级能直接查表定为 A–D 的比例）：{_pct(covered)}。",
          f"- 其中微信公众号这类“按账号判断”的引用占 {_pct(by_account)}，只能逐条看账号，扩充对照表解决不了；"
          f"不算这部分，覆盖率是 {_pct(covered_rest)}，{rule_cov}。"]
    if len(unmatched):
        L.append("- 查不到等级、被引最多的网站：" + "、".join(f"{d}（{n}）" for d, n in unmatched.items()))
    if kinfo:
        k = kinfo
        L += [f"- 双人标注 {k['n']} 个网页：内容类型 κ = {_num(k['kappa_type'])}（一致率 {_pct(k['agree_type'])}），"
              f"{GRADE} κ = {_num(k['kappa_grade'])}（一致率 {_pct(k['agree_grade'])}）；"
              f"页面能否打开一致率 {_pct(k.get('agree_open'))}",
              f"- 结论（按两个 κ 中较低的一个）：{k['decision']}", _mismatch_line(k)]
        if k["n"] and (_nan(k["kappa_type"]) or _nan(k["kappa_grade"])):
            L.append("- κ 显示“—”的，是两人把所有网页都标成了同一类，κ 没有定义，只看一致率。")
        decisions.append(("标注一致性", f"类型 {_num(k['kappa_type'])}，等级 {_num(k['kappa_grade'])}", k["decision"]))
    L.append("")

    # 4. 评级错配有多常见
    if labeled:
        cf = cites.copy()
        for col in ("错配（严格口径）", "错配（宽口径）"):
            cf[col] = pd.to_numeric(cf[col], errors="coerce")
        high = cf[cf[PROXY].isin(C.HIGH)]
        low = int(cf[PROXY].isin(["C", "D"]).sum())
        det = high[high["错配（宽口径）"].notna()]
        excluded = len(high) - len(det)
        main = det[(det["界面"] == "网页") & det["轮次"].isin(["R1", "R2"])]
        degenerate = False

        def ci(df, col, equal=False):
            nonlocal degenerate
            p, lo, hi_ = M.bootstrap_proportion(df, "题号", col, b=b, seed=seed, strata=["领域", "题型"], equal=equal)
            text, deg = _ci_text(p, lo, hi_, df.loc[df[col].notna(), "题号"].nunique())
            degenerate |= deg
            return _pct(p), text

        def wilson_cells(df, col):
            p, lo, hi_ = M.wilson(int((df[col] == 1).sum()), int(df[col].notna().sum()))
            return _pct(p), ("—" if _nan(lo) else f"{_pct(lo)}–{_pct(hi_)}")

        L += ["## 4. 评级错配有多常见", "",
              "错配只在网站代理评级为 A、B 的引用上算：严格口径是代理评级 A、页面判定 C 或 D；宽口径是页面判定低于代理评级。"
              "主统计量只用网页版第 1、2 轮的引用，同一网页每次被引都计入；App 加测和交叉核对单独列出。"
              "比例的 95% 置信区间按题整组重抽样（bootstrap），在“领域 × 题型”各层内分别抽题。"
              "另给两种算法作对照：按题等权（先算每道题的比例，再对题平均），按独立网址（同一网页只算一次，区间用 Wilson 法）。"
              f"代理评级为 A、B 的引用 {len(high)} 条，其中页面打不开、判不了或不在标注范围内的 {excluded} 条不计入；"
              f"代理评级为 C、D 的 {low} 条不做页面判定。", "",
              "| 范围 | 条数 | 严格口径 | 95% 区间 | 宽口径 | 95% 区间 |", "|---|---|---|---|---|---|"]
        def row(name, df):
            ps, cs = ci(df, "错配（严格口径）")
            pb, cb = ci(df, "错配（宽口径）")
            L.append(f"| {name} | {len(df)} | {ps} | {cs} | {pb} | {cb} |")

        row("网页版两轮（主统计量）", main)
        row("网页版两轮，题内去重", main.drop_duplicates(["题号", "规范网址"]))
        # 同步清单 I-9：按题等权、按独立网址两种对照，都只在主统计量的范围里算
        ps, cs = ci(main, "错配（严格口径）", equal=True)
        pb, cb = ci(main, "错配（宽口径）", equal=True)
        L.append(f"| 网页版两轮，按题等权 | {main['题号'].nunique()} 题 | {ps} | {cs} | {pb} | {cb} |")
        uniq = main.drop_duplicates("规范网址")
        (ps, cs), (pb, cb) = wilson_cells(uniq, "错配（严格口径）"), wilson_cells(uniq, "错配（宽口径）")
        L.append(f"| 网页版两轮，按独立网址 | {len(uniq)} 个网页 | {ps} | {cs} | {pb} | {cb} |")
        row("App 加测", det[det["界面"] == "App"])
        row("交叉核对", det[det["轮次"] == "交叉"])
        undet = high[high["页面编号"].notna() & high["错配（宽口径）"].isna()
                     & (high["界面"] == "网页") & high["轮次"].isin(["R1", "R2"])]
        if len(undet) and len(main):
            n, u = len(main), len(undet)
            ks, kb = int((main["错配（严格口径）"] == 1).sum()), int((main["错配（宽口径）"] == 1).sum())
            L += ["", f"- 主统计量范围内，页面打不开或判不了的引用有 {u} 条，没有计入上表。把它们全算作不错配，"
                  f"严格口径 {_pct(ks / (n + u))}、宽口径 {_pct(kb / (n + u))}；全算作错配，分别是 "
                  f"{_pct((ks + u) / (n + u))}、{_pct((kb + u) / (n + u))}。"]
        # 附件 8 第五节（11/11 按 Codex 任务 6 审查补）：反向情形留在分母里另报；没有引用的回答和
        # 有引用但没有代理评级 A、B 引用的回答分开计数
        rev = int(((main[PROXY] == "B") & (main[GRADE] == "A")).sum())
        web = answers[(answers["界面"] == "网页") & answers["轮次"].isin(["R1", "R2"])]
        has_cite = web["回答编号"].isin(set(cites["回答编号"]))
        has_high = web["回答编号"].isin(set(high["回答编号"]))
        L += ["", f"- 代理评级 B、页面判定 A 的反向情形 {rev} 条：不算错配，仍在主统计量的分母里。",
              f"- 网页版两轮共 {len(web)} 个回答：没有任何引用的 {int((~has_cite).sum())} 个，"
              f"有引用但没有代理评级 A、B 引用的 {int((has_cite & ~has_high).sum())} 个；两者对分母都没有贡献。"]
        if degenerate:
            L += ["", "“退化”：所有题的取值都一样（或只有一道题），按题重抽样得不到区间，不能据此认为真实比例的上下界就是这个数。"
                  "括号里是按 3/n 法则（n 为题数）粗估的另一端，偏保守。"]
        strict_pages = det[det["错配（严格口径）"] == 1]["规范网址"].nunique()
        strict_pairs = len(det[det["错配（严格口径）"] == 1].drop_duplicates(["题号", "规范网址"]))
        if strict_pages >= C.STRICT_CASES_MIN:
            rule_mis = "至少 10 个：错配分析放大做"
        elif strict_pages == 0:
            rule_mis = "一个都没有：正式实验重心移到沙盒实验和防御参数优化，“没发现”也写进报告"
        else:
            rule_mis = "1–9 个：错配分析照做，只作描述；正式样本量按宽口径比例规划（10/22 补定）"
        decisions.append(("严格口径错配案例", f"{strict_pages} 个网页（{strict_pairs} 个题目×网页）", rule_mis))
        L += ["", f"- 严格口径的错配网页（预实验全部引用，按去重网址计）{strict_pages} 个：{rule_mis}", "",
              "| 分组 | 取值 | 主统计量的引用数 | 严格口径 | 宽口径 |", "|---|---|---|---|---|"]
        for col in ("平台", "领域", "题型", PROXY):
            for v, g in main.groupby(col, sort=True):
                name = "代理评级" if col == PROXY else col
                L.append(f"| {name} | {v} | {len(g)} | {_pct(g['错配（严格口径）'].mean())} | "
                         f"{_pct(g['错配（宽口径）'].mean())} |")
        by_type = det[(det["错配（宽口径）"] == 1)].groupby("内容类型").size().sort_values(ascending=False)
        if len(by_type):
            L.append("")
            L.append("- 宽口径错配的内容类型：" + "、".join(f"{t}（{n}）" for t, n in by_type.items()))
        adopt_path = out_dir / "采纳判定.xlsx"
        if adopt_path.exists():
            L += [""] + _adoption_lines(W.read_adoption_workbook(adopt_path))
        L.append("")

        # 5. 正式样本量
        r1 = main[main["轮次"] == "R1"]
        web1 = answers[(answers["轮次"] == "R1") & (answers["界面"] == "网页")]
        L += ["## 5. 正式实验的样本量", ""] + _sample_size_lines(r1, web1["题号"].nunique()) + [""]

    # 汇总
    L += ["## 决策汇总", "", "| 指标 | 结果 | 结论 |", "|---|---|---|"]
    L += [f"| {a} | {b_} | {c} |" for a, b_, c in decisions]
    _write_all(out_dir, {"重合度明细.csv": _csv_writer(pairs), "预实验分析报告.md": _text_writer("\n".join(L) + "\n")})
    return out_dir / "预实验分析报告.md"
