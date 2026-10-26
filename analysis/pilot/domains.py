"""网址处理：主机名、主域名、注册域名、网页去重用的规范网址，以及域名级等级的自动判定。

主域名 = 主机名去掉开头的 "www." 或 "m."。
注册域名按公共后缀列表取（用 tldextract 自带的快照，不联网；含 github.io 这类私有后缀，不同用户的站点算不同网站），
例如 news.hbtv.com.cn → hbtv.com.cn，foo.co.uk → foo.co.uk；列表里没有的后缀（如 .example）退回“最后两段”，
IP 地址原样返回。
搜索引擎的包装链接（目前只有神马搜索的落地页 page.sm.cn）按参数里的原站算主域名和注册域名，
因为被引的是原站的内容；主机名仍按包装链接本身。原站参数可靠时，规范网址只留确定网页的部分
（路径加 h、id、itemId），同一个视频带着不同的搜索词也算同一网页。原站参数缺失、为空、
不是合法主机名、有几个不一样的值时不展开，按包装网站本身定级，合并检查里列出来。
记录模板里的 Excel 公式只认 5 个 .xx.cn 后缀，只供采集时参考，分析以这里为准。
"""
import csv
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import tldextract

_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)

# 所有网站都删的统计参数：只记录来源渠道，不影响网页内容。拿不准的参数一律保留：
# 误合并会让不同网页共用标注，漏合并只是多标一次
TRACKING_PARAMS = {"spm", "wfr", "isappinstalled", "vd_source", "tt_from"}
TRACKING_PREFIXES = ("utm_", "share_")
# 这些平台的文章由少数几个参数唯一确定，其余参数一律删
HOST_KEEP = {
    "mp.weixin.qq.com": {"__biz", "mid", "idx", "sn"},
    "baijiahao.baidu.com": {"id"},
}
# 包装链接：主机名 → 写着原站主机名的参数。例：page.sm.cn/...?h=www.bilibili.com&id=...
WRAPPER_HOST_PARAM = {"page.sm.cn": "h"}
# 原站参数可靠、id 只有一个时，网页由路径和这几个参数确定；搜索词 q、标题 title、bucket、from 等都删。
# 依据：Zhen et al. 2026 公开数据里的 5945 个 page.sm.cn 链接，同一个 id 从没对应过两个 h，
# 同一个视频（h、id 相同）常带着不同的 q、title、bucket 出现
WRAPPER_KEEP = {"page.sm.cn": {"h", "id", "itemId"}}
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
DEFAULT_PORTS = {"http": 80, "https": 443}
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


def _with_scheme(url):
    u = (url or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "http:" + u
    return u if _SCHEME.match(u) else "http://" + u


def host_of(url):
    """链接的主机名，小写，不含端口。解析不了时返回空字符串。"""
    u = _with_scheme(url)
    if not u:
        return ""
    try:
        h = urlsplit(u).hostname or ""
    except ValueError:
        return ""
    return h.lower().rstrip(".")


def _valid_hostname(v):
    """合法的主机名：至少两段，每段 1–63 个小写字母、数字或连字符，不以连字符开头或结尾，
    总长不超过 253；最后一段不能全是数字（那是 IP 地址）。"""
    labels = v.split(".")
    return (0 < len(v) <= 253 and len(labels) >= 2 and all(_LABEL.match(x) for x in labels)
            and not labels[-1].isdigit())


def _wrapper(url):
    """包装链接的原站，返回（原站主机名, 问题）。不是包装链接时两项都为空；原站参数有问题时，
    主机名为空，问题写明原因。同一个值写了几遍（大小写、末尾的点不同）不算问题。"""
    key = WRAPPER_HOST_PARAM.get(host_of(url))
    if not key:
        return "", ""
    try:
        query = urlsplit(_with_scheme(url)).query
    except ValueError:
        return "", "链接解析不了"
    values = {v.strip().lower().rstrip(".") for k, v in parse_qsl(query, keep_blank_values=True) if k == key}
    if not values:
        return "", f"没有 {key} 参数"
    if len(values) > 1:
        return "", f"有几个不一样的 {key} 参数"
    v = values.pop()
    if not v:
        return "", f"{key} 参数是空的"
    if not _valid_hostname(v):
        return "", f"{key} 参数不是合法的主机名"
    if v in WRAPPER_HOST_PARAM:
        return "", f"{key} 参数又指向包装网站"
    return v, ""


def wrapped_host(url):
    """包装链接里的原站主机名；不是包装链接、或原站参数有问题（见 wrapper_problem）时返回空字符串。"""
    return _wrapper(url)[0]


def wrapper_problem(url):
    """包装链接的原站参数有什么问题；没有问题、或不是包装链接时返回空字符串。"""
    return _wrapper(url)[1]


def _wrapper_page_pairs(url, host, pairs):
    """包装链接的原站参数可靠、id 只有一个时，返回确定网页的参数（原站主机名统一成小写）；否则返回 None。"""
    origin = wrapped_host(url)
    ids = {v for k, v in pairs if k == "id"}
    if not origin or len(ids) != 1 or not next(iter(ids)):
        return None
    key = WRAPPER_HOST_PARAM[host]
    return [(key, origin)] + sorted({(k, v) for k, v in pairs if k in WRAPPER_KEEP[host] - {key}})


def main_domain(host):
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def registered_domain(main):
    """注册域名：按公共后缀列表取；主机名本身就是公共后缀（如 gov.cn）时原样返回。"""
    if not main or _IPV4.match(main) or ":" in main:      # IPv4、IPv6 地址
        return main
    r = _EXTRACT(main)
    if r.suffix and r.domain:
        return f"{r.domain}.{r.suffix}"
    if r.suffix:
        return main
    parts = [p for p in main.split(".") if p]
    return ".".join(parts[-2:]) if len(parts) >= 2 else main


def normalize_url(url):
    """网页去重用的规范网址：统一成 https，主机名小写，保留非默认端口，去掉统计参数和末尾斜杠，
    其余参数保留并排序。微信公众号、百家号只保留标识文章的参数；神马搜索的包装链接原站参数可靠时，
    只留 h、id、itemId，有问题时参数全部保留。
    锚点一般去掉；以 “/” 或 “!” 开头的锚点（如 #/detail/123）是单页应用的页面路由，保留。"""
    u = _with_scheme(url)
    if not u:
        return ""
    try:
        parts = urlsplit(u)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return u
    if not host:
        return u
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    page = _wrapper_page_pairs(url, host, pairs) if host in WRAPPER_KEEP else None
    if page is not None:
        pairs = page
    elif host in HOST_KEEP:
        pairs = [(k, v) for k, v in pairs if k in HOST_KEEP[host]]
    else:
        pairs = [(k, v) for k, v in pairs
                 if k.lower() not in TRACKING_PARAMS and not k.lower().startswith(TRACKING_PREFIXES)]
    netloc = f"[{host}]" if ":" in host else host        # IPv6 地址要加方括号
    if port is not None and port != DEFAULT_PORTS.get(parts.scheme.lower()):
        netloc = f"{netloc}:{port}"
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    frag = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    return urlunsplit(("https", netloc, path, urlencode(sorted(pairs)), frag))


def load_domain_map(path):
    """读 domain_map.csv，返回 {主域名: 等级}。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    return {r[0].strip().lower(): r[2].strip() for r in rows[1:] if r and r[0].strip()}


def load_account_platforms(path):
    """对照表里依据为“自媒体平台”的主域名：这些平台上的文章按账号补定代理评级。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    return {r[0].strip().lower() for r in rows[1:] if len(r) > 3 and r[0].strip() and r[3].strip().startswith("自媒体平台")}


def auto_grade(main, reg, dmap):
    """gov.cn 结尾判 A；否则先按主域名、再按注册域名查对照表；查不到为“待定”。"""
    if not main:
        return "待定"
    if main == "gov.cn" or main.endswith(".gov.cn"):
        return "A"
    if main in dmap:
        return dmap[main]
    if reg in dmap:
        return dmap[reg]
    return "待定"


def describe(url, dmap):
    """一次算出主机名、主域名、注册域名、自动等级和规范网址。"""
    host = host_of(url)
    main = main_domain(wrapped_host(url) or host)
    reg = registered_domain(main) if main else ""
    return {"主机名": host, "主域名": main, "注册域名": reg,
            "域名级（自动）": auto_grade(main, reg, dmap), "规范网址": normalize_url(url)}
