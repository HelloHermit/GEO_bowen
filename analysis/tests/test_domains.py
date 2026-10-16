from analysis.pilot import config as C
from analysis.pilot.domains import (auto_grade, describe, host_of, load_domain_map, main_domain, normalize_url,
                                    registered_domain)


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
