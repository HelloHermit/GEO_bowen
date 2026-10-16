"""网址处理：主机名、主域名、注册域名、网页去重用的规范网址，以及域名级等级的自动判定。

主域名和注册域名的规则与记录模板里的 Excel 公式一致：
主域名 = 主机名去掉开头的 "www." 或 "m."；
注册域名 = 最后两段，以 .com.cn / .gov.cn / .org.cn / .net.cn / .edu.cn 结尾时取最后三段。
"""
import csv
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SUFFIX3 = (".com.cn", ".gov.cn", ".org.cn", ".net.cn", ".edu.cn")

# 只影响来源统计、不影响网页内容的参数，去重时删掉
TRACKING_PARAMS = {
    "spm", "from", "for", "wfr", "isappinstalled", "share_from", "share_source", "share_token", "share_medium",
    "scene", "subscene", "sessionid", "clicktime", "enterid", "ascene", "devicetype", "version", "nettype",
    "abtest_cookie", "lang", "exportkey", "pass_ticket", "wx_header", "chksm", "srcid", "sharer_shareid",
    "sharer_sharetime", "vd_source", "share_plat", "timestamp", "tt_from", "utm_source", "utm_medium",
    "utm_campaign", "utm_term", "utm_content",
}


def _with_scheme(url):
    u = (url or "").strip()
    if not u:
        return ""
    return u if "//" in u else "http://" + u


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


def main_domain(host):
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def registered_domain(main):
    parts = [p for p in main.split(".") if p]
    k = 3 if main.endswith(SUFFIX3) else 2
    return ".".join(parts[-k:]) if len(parts) >= k else main


def normalize_url(url):
    """网页去重用的规范网址：统一协议、小写主机名、去掉锚点和统计参数、去掉末尾斜杠，保留其余参数并排序。"""
    u = _with_scheme(url)
    if not u:
        return ""
    try:
        parts = urlsplit(u)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return u
    if not host:
        return u
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                   if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_"))
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(query), ""))


def load_domain_map(path):
    """读 domain_map.csv，返回 {主域名: 等级}。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    return {r[0].strip().lower(): r[2].strip() for r in rows[1:] if r and r[0].strip()}


def auto_grade(main, reg, dmap):
    """与模板公式相同：gov.cn 结尾判 A；否则先按主域名、再按注册域名查对照表；查不到为“待定”。"""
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
    main = main_domain(host)
    reg = registered_domain(main) if main else ""
    return {"主机名": host, "主域名": main, "注册域名": reg,
            "域名级（自动）": auto_grade(main, reg, dmap), "规范网址": normalize_url(url)}
