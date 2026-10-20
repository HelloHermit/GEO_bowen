from analysis.pilot import config as C
from analysis.pilot.domains import (auto_grade, describe, host_of, load_domain_map, main_domain, normalize_url,
                                    registered_domain, wrapped_host, wrapper_problem)


def test_host_and_main_domain():
    assert host_of("https://WWW.People.com.cn:443/n1/a.html") == "www.people.com.cn"
    assert host_of("people.com.cn/n1/a.html") == "people.com.cn"
    assert host_of("") == "" and host_of("   ") == ""
    assert main_domain("www.xinhuanet.com") == "xinhuanet.com"
    assert main_domain("m.sohu.com") == "sohu.com"
    assert main_domain("mp.weixin.qq.com") == "mp.weixin.qq.com"


def test_registered_domain():
    assert registered_domain("news.hbtv.com.cn") == "hbtv.com.cn"
    assert registered_domain("health.people.com.cn") == "people.com.cn"
    assert registered_domain("wjw.hubei.gov.cn") == "hubei.gov.cn"
    assert registered_domain("mp.weixin.qq.com") == "qq.com"
    assert registered_domain("localhost") == "localhost"


def test_normalize_url():
    a = normalize_url("http://WWW.Example.com/a/b/?utm_source=x&b=2&spm=1&a=1#top")
    assert a == "https://www.example.com/a/b?a=1&b=2"
    wx = "https://mp.weixin.qq.com/s?__biz=MzA5==&mid=1&idx=1&sn=ab"
    assert normalize_url(wx + "&chksm=8f&scene=21") == normalize_url(wx)
    assert "__biz" in normalize_url(wx)
    assert normalize_url("https://a.com/") == "https://a.com/"


def test_auto_grade_with_repo_map():
    dmap = load_domain_map(C.DOMAIN_MAP)
    assert auto_grade("nhc.gov.cn", "nhc.gov.cn", dmap) == "A"
    assert auto_grade("wjw.hubei.gov.cn", "hubei.gov.cn", dmap) == "A"
    assert describe("https://health.people.com.cn/n1/x.html", dmap)["域名级（自动）"] == "A"
    # 先按主域名查：微信公众号按账号判断，不会落到 qq.com 的等级
    assert describe("https://mp.weixin.qq.com/s?__biz=1", dmap)["域名级（自动）"] == C.BY_ACCOUNT
    assert describe("https://www.demo-site.example/x", dmap)["域名级（自动）"] == "待定"
    assert auto_grade("", "", dmap) == "待定"


def test_normalize_url_keeps_what_tells_pages_apart():
    # 参数、端口、单页应用的路由不同，就是不同网页
    assert normalize_url("https://a.example/item?lang=zh") != normalize_url("https://a.example/item?lang=en")
    assert normalize_url("https://a.example:8443/x") != normalize_url("https://a.example:9443/x")
    assert normalize_url("https://a.example:443/x") == normalize_url("http://a.example:80/x/") == "https://a.example/x"
    assert normalize_url("https://m.a.example/#/detail/1") != normalize_url("https://m.a.example/#/detail/2")
    assert normalize_url("https://a.example/x#top") == "https://a.example/x"
    assert normalize_url("https://a.example/?share_source=copy&utm_medium=x&id=3") == "https://a.example/?id=3"
    # 没写协议、以 // 开头、路径里有双斜杠
    assert normalize_url("x.example/a//b") == "https://x.example/a//b"
    assert host_of("//x.example/a") == "x.example"
    assert normalize_url("http://[::1]:8080/a") == "https://[::1]:8080/a"


def test_normalize_url_platform_whitelists():
    wx = "https://mp.weixin.qq.com/s?__biz=MzA5==&mid=1&idx=1&sn=ab"
    assert normalize_url(wx + "&chksm=8f&scene=21&from=timeline#wechat_redirect") == normalize_url(wx)
    assert normalize_url(wx) != normalize_url(wx.replace("idx=1", "idx=2"))
    bjh = "https://baijiahao.baidu.com/s?id=1790"
    assert normalize_url(bjh + "&wfr=spider&for=pc") == normalize_url(bjh)
    # 别的网站上的 from、scene 拿不准，保留
    assert normalize_url("https://a.example/x?from=1") != normalize_url("https://a.example/x?from=2")


def test_registered_domain_uses_public_suffix_list():
    assert registered_domain("foo.co.uk") == "foo.co.uk"
    assert registered_domain("bar.co.uk") == "bar.co.uk"
    assert registered_domain("shop.foo.com.hk") == "foo.com.hk"
    assert registered_domain("gov.cn") == "gov.cn"
    assert registered_domain(main_domain("www.gov.cn")) == "gov.cn"
    assert registered_domain("alice.github.io") == "alice.github.io"     # 私有后缀：不同用户的站点是不同网站
    assert registered_domain("10.0.0.1") == "10.0.0.1"
    assert registered_domain("www.demo-zixun.example") == "demo-zixun.example"   # 列表里没有的后缀


def test_wrapper_links_are_graded_by_the_original_site():
    dmap = load_domain_map(C.DOMAIN_MAP)
    url = "https://page.sm.cn/blm/video-page-710/video?h=www.bilibili.com&id=26_7960f4&q=%E6%AF%94"
    assert wrapped_host(url) == "www.bilibili.com"
    d = describe(url, dmap)
    # 主机名、规范网址按包装链接本身；主域名、注册域名和等级按原站
    assert d["主机名"] == "page.sm.cn" and d["规范网址"].startswith("https://page.sm.cn/")
    assert d["主域名"] == "bilibili.com" and d["注册域名"] == "bilibili.com"
    assert d["域名级（自动）"] == dmap["bilibili.com"]
    # 参数缺失、不像主机名、或又是包装链接的，不展开，按 sm.cn 本身查
    for bad in ("https://page.sm.cn/x?id=1", "https://page.sm.cn/x?h=not a host",
                "https://page.sm.cn/x?h=page.sm.cn", "https://page.sm.cn/x?h="):
        assert wrapped_host(bad) == "" and describe(bad, dmap)["注册域名"] == "sm.cn"
        assert wrapper_problem(bad)
    # 别的网站的 h 参数不当包装链接
    assert wrapped_host("https://www.bilibili.com/video?h=www.sohu.com") == ""
    assert wrapper_problem("https://www.bilibili.com/video?h=www.sohu.com") == ""
    assert wrapper_problem(url) == ""


def test_wrapper_host_must_be_a_valid_hostname():
    # Codex 评审：-bad.gov.cn 这类非法主机名不能展开，否则会按 gov.cn 判成 A
    dmap = load_domain_map(C.DOMAIN_MAP)
    fallback = describe("https://page.sm.cn/video?id=7", dmap)["域名级（自动）"]
    for h in ("-bad.gov.cn", "bad-.gov.cn", "a" * 64 + ".gov.cn", "a..gov.cn", "1.2.3.4",
              "www.bilibili.com:443", "gov.cn/x", "iknow.v4_3.quark.cn", "localhost"):
        url = f"https://page.sm.cn/video?h={h}&id=7"
        d = describe(url, dmap)
        assert wrapped_host(url) == "" and wrapper_problem(url), h
        assert d["注册域名"] == "sm.cn" and d["域名级（自动）"] == fallback, h
    ok = "a" * 63 + ".gov.cn"
    assert wrapped_host(f"https://page.sm.cn/video?h={ok}&id=7") == ok
    assert wrapped_host("https://page.sm.cn/video?h=WWW.Bilibili.COM.&id=7") == "www.bilibili.com"


def test_conflicting_wrapper_hosts_do_not_depend_on_order():
    # Codex 评审：两个不一样的 h，只换了先后，规范网址相同，等级也必须相同
    dmap = load_domain_map(C.DOMAIN_MAP)
    a = "https://page.sm.cn/video?id=7&h=www.people.com.cn&h=www.bilibili.com"
    b = "https://page.sm.cn/video?id=7&h=www.bilibili.com&h=www.people.com.cn"
    assert wrapped_host(a) == wrapped_host(b) == ""
    assert "几个不一样" in wrapper_problem(a) and "几个不一样" in wrapper_problem(b)
    assert describe(a, dmap) == describe(b, dmap)
    assert describe(a, dmap)["注册域名"] == "sm.cn"
    # 同一个值写了两遍（大小写不同）不算冲突
    same = "https://page.sm.cn/video?id=7&h=www.bilibili.com&h=WWW.bilibili.com"
    assert wrapped_host(same) == "www.bilibili.com" and wrapper_problem(same) == ""


def test_wrapper_pages_are_identified_by_path_host_and_id():
    # 同一个视频带着不同的搜索词、标题、统计参数，算同一网页
    base = "https://page.sm.cn/blm/video-page-710/video?h=www.bilibili.com&id=26_79"
    one = normalize_url(base + "&q=%E6%AF%94&title=a&bucket=1&from=x&uc_param_str=dn")
    two = normalize_url(base + "&q=%E4%BA%9A&title=b&highLight=c")
    assert one == two == "https://page.sm.cn/blm/video-page-710/video?h=www.bilibili.com&id=26_79"
    assert normalize_url(base.replace("h=www.bilibili.com", "h=WWW.Bilibili.com")) == one
    # 视频、页面类型、条目不同，就是不同网页
    assert normalize_url(base.replace("26_79", "26_80")) != one
    assert normalize_url(base.replace("video-page-710/video", "midpage-317/index")) != one
    assert normalize_url(base + "&itemId=1") != normalize_url(base + "&itemId=2")
    # 没有 id、id 有几个、原站参数有问题的，参数全部保留，不合并
    for url in ("https://page.sm.cn/x?h=www.bilibili.com&q=1",
                "https://page.sm.cn/x?h=www.bilibili.com&id=1&id=2&q=1",
                "https://page.sm.cn/x?h=-bad.gov.cn&id=7&q=1",
                "https://page.sm.cn/x?h=www.people.com.cn&h=www.bilibili.com&id=7&q=1"):
        assert normalize_url(url) != normalize_url(url.replace("q=1", "q=2")), url
