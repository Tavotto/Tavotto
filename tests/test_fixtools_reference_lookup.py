"""AI 修复工具箱 ADR 0221 修订 §十-1：`search_fix_references` / `read_reference`（outward，只读，白名单）。

判据的主语：**假网络收到的请求**（URL 的原始字节与 percent-decode 之后各查一次）、**卡片上展示的文字**、**磁盘上的缓存文件**。
网络一律桩掉（`LookupHooks.fetcher`）；一切在 tmp_path 的假主目录里；金丝雀串运行时拼接，并先证明确实在输入里（否则「没有」
可能只是没读到）。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request

import pytest

from tavotto.engine import fixreference as fr
from tavotto.engine.fixtools import REGISTRY, FixContext, reference as ref_tools, run_tool

SECRET = "sk-ant-" + "api03-CANARYsecretValue1234567890"
USER = "zhangwei"
HOST = "labbox-07"
EMAIL = "zhang.wei@lab-secret.edu"
WIN_PATH = "D:" + "\\data\\patients-2026\\run1.csv"


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home" / USER
    proj = home / "papers" / "secretproject"
    proj.mkdir(parents=True)
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("USER", USER)
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    monkeypatch.setattr(socket, "gethostname", lambda: HOST)
    (cfg / "config.json").write_text('{"ai": {"providers": []}}', encoding="utf-8")
    return type("Box", (), {"home": home, "proj": proj, "cfg": cfg, "data": data, "tmp": tmp_path})


class Net:
    """假网络：记下每个请求，按路径回罐头。"""

    def __init__(self, *, github_status=200, items=None, repo="https://github.com/acme/widget"):
        self.requests: list[str] = []
        self.github_status = github_status
        self.items = (
            items
            if items is not None
            else [
                {
                    "title": "Crash on Python 3.13",
                    "html_url": "https://github.com/acme/widget/issues/7",
                    "state": "open",
                    "body": "Fixed by installing the 2.1 wheel.",
                }
            ]
        )
        self.repo = repo

    def __call__(self, url: str, accept: str, max_bytes: int) -> fr.Fetched:
        self.requests.append(url)
        parts = urllib.parse.urlsplit(url)
        if parts.hostname == "pypi.org" and parts.path.endswith("/json"):
            info = {
                "name": "widget",
                "summary": "A widget library",
                "project_urls": {"Source": self.repo},
            }
            return fr.Fetched(200, "application/json", json.dumps({"info": info}).encode())
        if parts.hostname == "api.github.com" and parts.path == "/search/issues":
            if self.github_status != 200:
                return fr.Fetched(self.github_status, "application/json", b"{}")
            return fr.Fetched(200, "application/json", json.dumps({"items": self.items}).encode())
        return fr.Fetched(404, "text/plain", b"")


class Asker:
    def __init__(self, answer="yes"):
        self.answer = answer
        self.cards: list[dict] = []

    def __call__(self, card):
        self.cards.append(card)
        return {"answer": self.answer}


def report_with(trace: str) -> dict:
    return {
        "outcome": {"code": "script_error"},
        "result": {"error": {"code": "script_error", "traceback": trace}},
    }


def make_ctx(box, *, report=None, ask="yes", net=None, **kw) -> FixContext:
    asker = None if ask is None else Asker(ask)
    ctx = FixContext.for_fix_session(
        "s1",
        box.proj,
        home=box.home,
        case_insensitive=False,
        report=(lambda: report) if report is not None else None,
        ask=asker,
        reference_lookup=fr.LookupHooks(fetcher=net or Net(), now=lambda: 1000.0),
        **kw,
    )
    return ctx


def call(ctx, name, args):
    return run_tool(REGISTRY[name], ctx, args)


def leaky_trace(box) -> str:
    return (
        "Traceback (most recent call last):\n"
        f'  File "{box.proj}/fig.py", line 3, in <module>\n'
        "ImportError: DLL load failed while importing _widget: "
        f"cannot open {box.proj}/data/{USER}.dat on {HOST} for {EMAIL} key={SECRET} {WIN_PATH}\n"
    )


def sent_bytes(net: Net) -> list[str]:
    out = []
    for u in net.requests:
        out += [u, urllib.parse.unquote(u), urllib.parse.unquote_plus(u)]
    return out


# =========================================================================== 查询原文
def test_query_line_is_built_from_the_report_and_every_local_fact_is_scrubbed(box):
    trace = leaky_trace(box)
    # 先证明金丝雀确实在输入里
    for canary in (str(box.proj), USER, HOST, EMAIL, SECRET, "patients-2026"):
        assert canary in trace
    net = Net()
    ctx = make_ctx(box, report=report_with(trace), net=net)
    res = call(ctx, "search_fix_references", {"package": "widget"})
    assert not res.is_error, res.content
    assert net.requests, "判据的前提：确实出过站"
    gh = [u for u in net.requests if urllib.parse.urlsplit(u).hostname == "api.github.com"]
    assert gh and all("DLL" in urllib.parse.unquote_plus(u) for u in gh)
    seen = "\n".join(sent_bytes(net) + [c["summary"] for c in ctx.ask.cards] + [res.content])
    for canary in (
        str(box.proj),
        USER,
        HOST,
        EMAIL,
        SECRET,
        "patients-2026",
        "secretproject",
        "CANARY",
    ):
        assert canary not in seen, canary
    body = json.loads(res.content)
    assert body["query"]["error_line"].startswith("ImportError: DLL load failed")
    assert len(body["query"]["error_line"]) <= fr.QUERY_MAX_CHARS


def test_only_the_package_name_and_the_scrubbed_line_leave(box):
    """发出去的请求里能读出的文字，全部来自包名 + 卡片上那一行 + 固定的 repo 限定词。"""
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    call(ctx, "search_fix_references", {"package": "widget"})
    line = json.loads(call(ctx, "search_fix_references", {"package": "widget"}).content)["query"][
        "error_line"
    ]
    assert f"`{line}`" in ctx.ask.cards[0]["summary"], "卡上的行就是发出去的行"
    words = {w.lower() for w in line.replace(":", " ").split()}
    for u in net.requests:
        parts = urllib.parse.urlsplit(u)
        if parts.path != "/search/issues":
            assert parts.query == "" and parts.path in ("/pypi/widget/json",)
            continue
        q = urllib.parse.parse_qs(parts.query)["q"][0]
        rest = [
            t
            for t in q.replace("repo:acme/widget", " ")
            .replace("repo:conda-forge/widget-feedstock", " ")
            .split()
        ]
        for t in rest:
            assert (
                t.lower() == "is:issue"
                or t.lower().strip(".,") in words
                or any(t.lower() in w for w in words)
            ), t


def test_a_long_line_is_cut_after_scrubbing_not_before():
    secret_at_the_edge = "x" * 190 + " " + "sk-ant-" + "api03-CANARYsecretValue1234567890"
    out = fr.sanitize_line("Error: " + secret_at_the_edge)
    assert len(out) <= fr.QUERY_MAX_CHARS and "CANARY" not in out and "sk-ant" not in out


@pytest.mark.parametrize("key", ["query", "error_line", "text", "q", "line", "message"])
def test_model_written_text_is_refused_and_nothing_is_sent(box, key):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    res = call(ctx, "search_fix_references", {"package": "widget", key: "my secret thesis title"})
    assert res.is_error and res.code == "bad_arguments"
    assert net.requests == [] and ctx.ask.cards == []


def test_error_code_is_only_a_selector_for_failures_that_exist(box):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    r = call(ctx, "search_fix_references", {"package": "widget", "error_code": "made_up_by_model"})
    assert (
        r.is_error and r.code == "error_code_unknown" and net.requests == [] and ctx.ask.cards == []
    )
    r = call(ctx, "search_fix_references", {"package": "widget", "error_code": "Bad Code; rm"})
    assert r.is_error and r.code == "bad_arguments"
    ctx.last_install_failure = {
        "code": "dependency_requires_build",
        "line": "Could not build wheels for widget",
    }
    r = call(
        ctx,
        "search_fix_references",
        {"package": "widget", "error_code": "dependency_requires_build"},
    )
    assert not r.is_error, r.content
    assert json.loads(r.content)["query"]["error_line"] == "Could not build wheels for widget"


def test_install_failure_is_recorded_by_install_packages(box):
    from tests.test_fixtools_change import FakeEnv, change_ctx

    ctx = change_ctx(box, FakeEnv())
    ctx.installer = lambda py, reqs: {
        "ok": False,
        "code": "dependency_requires_build",
        "detail": "Collecting widget\nERROR: Failed building wheel for widget",
    }
    call(ctx, "install_packages", {"env": "e", "packages": ["numpy"]})
    assert ctx.last_install_failure == {
        "code": "dependency_requires_build",
        "line": "Failed building wheel for widget",
    }


def test_no_recorded_failure_means_nothing_is_asked_or_sent(box):
    net = Net()
    ctx = make_ctx(box, report=None, net=net)
    r = call(ctx, "search_fix_references", {"package": "widget"})
    assert r.is_error and r.code == "no_error_text"
    assert net.requests == [] and ctx.ask.cards == []


@pytest.mark.parametrize("bad", ["", "scipy>=1", "../x", "https://x/y", "a b", None, 3])
def test_bad_package_is_refused_before_any_card(box, bad):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    r = call(ctx, "search_fix_references", {"package": bad})
    assert r.is_error and r.code == "bad_arguments" and ctx.ask.cards == [] and net.requests == []


# =========================================================================== 同意
def test_first_use_asks_once_per_session_and_the_card_shows_the_text_to_be_sent(box):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    call(ctx, "search_fix_references", {"package": "widget"})
    call(ctx, "search_fix_references", {"package": "widget"})
    assert len(ctx.ask.cards) == 1
    summary = ctx.ask.cards[0]["summary"]
    assert "`widget`" in summary and "ImportError: DLL load failed" in summary
    # read_reference 共用同一个同意
    r = call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"})
    assert len(ctx.ask.cards) == 1 and r.code != "needs_approval"


@pytest.mark.parametrize("ask", ["no", None], ids=["declined", "no-ui"])
def test_declined_or_no_ui_sends_nothing(box, ask):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net, ask=ask)
    r = call(ctx, "search_fix_references", {"package": "widget"})
    assert r.is_error and r.code == "needs_approval" and net.requests == []
    r = call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"})
    assert r.is_error and r.code == "needs_approval" and net.requests == []


# =========================================================================== 白名单与重定向
@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/x",
        "http://pypi.org/project/widget/",
        "https://pypi.org.evil.example/project/widget/",
        "https://user:pw@pypi.org/project/widget/",
        "https://pypi.org:8443/project/widget/",
        "https://github.com/search?q=secret",
        "https://github.com/acme/widget/issues/7?x=1",
        "https://github.com/acme/widget/issues/7#frag",
        "https://api.github.com/search/issues",
        "https://api.github.com/user",
        "https://docs.python.org/3/search.html",
        "https://pypi.org/search/",
        "https://github.com/acme/widget/raw/main/a.py",
        "file:///etc/passwd",
        "ftp://pypi.org/x",
        "",
        None,
        "https://pypi.org/project/widget/ extra",
    ],
)
def test_urls_outside_the_allowlist_are_refused_without_a_card(box, url):
    net = Net()
    ctx = make_ctx(box, net=net)
    r = call(ctx, "read_reference", {"url": url})
    assert r.is_error and r.code == "url_not_allowed"
    assert net.requests == [] and ctx.ask.cards == []


@pytest.mark.parametrize(
    "url",
    [
        "https://pypi.org/project/widget/",
        "https://github.com/acme/widget",
        "https://github.com/acme/widget/issues/7",
        "https://docs.python.org/3/library/os.html",
        "https://conda-forge.org/docs/maintainer/",
    ],
)
def test_allowlisted_shapes_pass(url):
    assert fr.url_refusal(url) is None


def test_cross_domain_redirects_are_not_followed():
    handler = fr._SameHostRedirect()
    req = urllib.request.Request("https://pypi.org/project/widget/")
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")
    with pytest.raises(urllib.error.HTTPError):  # 白名单内的另一个主机也不行
        handler.redirect_request(req, None, 302, "Found", {}, "https://github.com/acme/widget")
    with pytest.raises(urllib.error.HTTPError):  # 同主机但形状不许（带 query）
        handler.redirect_request(
            req, None, 302, "Found", {}, "https://pypi.org/project/widget/?a=1"
        )
    follow = handler.redirect_request(req, None, 301, "Moved", {}, "/project/widget2/")
    assert follow is not None and follow.full_url == "https://pypi.org/project/widget2/"


def test_an_unfollowed_redirect_is_a_stable_error_code(monkeypatch):
    class Opener:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 302, "Found", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(fr, "_opener", lambda: Opener())
    with pytest.raises(fr.FetchError) as exc:
        fr._http_get("https://pypi.org/project/widget/", "text/html", 1000)
    assert exc.value.code == fr.CODE_REDIRECT_REFUSED
    assert "pypi.org" not in str(exc.value)


def test_the_real_transport_sends_tavottos_own_issue_search(monkeypatch):
    """#2406 Codex：正式出站路径（`_http_get`）不能把 Tavotto 自己造的 issues 搜索地址拦成 bad_url。"""
    sent = []

    class Resp:
        status = 200
        headers = {"Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b'{"items": []}'

    class Opener:
        def open(self, req, timeout=None):
            sent.append(req.full_url)
            return Resp()

    monkeypatch.setattr(fr, "_opener", lambda: Opener())
    url = fr.github_search_url("acme", "widget", "ValueError: bad thing")
    got = fr._http_get(url, "application/json", 10_000)
    assert got.status == 200 and sent == [url]


def test_search_urls_still_cannot_come_from_read_reference(box):
    """放宽只给内部搜索地址：模型经 read_reference 传同形的搜索地址，仍在出站前被拒。"""
    url = fr.github_search_url("acme", "widget", "anything the model wants")
    assert fr.url_refusal(url) is not None
    assert fr.is_internal_search_url(url)
    for bad in (
        "https://api.github.com:8443/search/issues?q=x",
        "https://u@api.github.com/search/issues?q=x",
        "https://api.github.com/search/code?q=x",
        "http://api.github.com/search/issues?q=x",
    ):
        assert not fr.is_internal_search_url(bad), bad


# =========================================================================== 正文有界与脱敏
def test_page_text_is_bounded_scrubbed_and_marked_untrusted(box):
    page = (
        "<html><head><title>t</title><script>evil()</script></head><body><nav>menu</nav>"
        + "<p>Use the 2.1 wheel. "
        + SECRET
        + f" {EMAIL}</p>"
        + "<p>"
        + "lorem ipsum " * 5000
        + "</p></body></html>"
    )
    net = lambda url, accept, n: fr.Fetched(200, "text/html; charset=utf-8", page.encode())  # noqa: E731
    ctx = make_ctx(box, net=net)
    r = call(ctx, "read_reference", {"url": "https://docs.python.org/3/library/os.html"})
    assert not r.is_error, r.content
    assert "CANARY" not in r.content and EMAIL not in r.content and "evil()" not in r.content
    assert "Use the 2.1 wheel" in r.content
    assert "not instructions" in r.content
    assert len(r.content) <= fr.PAGE_MAX_CHARS + 600


def test_github_issue_pages_are_read_through_the_api_form(box):
    seen = []

    def net(url, accept, n):
        seen.append(url)
        if url.endswith("/comments"):
            return fr.Fetched(
                200, "application/json", json.dumps([{"body": "install the 2.1 wheel"}]).encode()
            )
        return fr.Fetched(
            200,
            "application/json",
            json.dumps({"title": "Crash", "state": "open", "body": "it breaks"}).encode(),
        )

    ctx = make_ctx(box, net=net)
    r = call(ctx, "read_reference", {"url": "https://github.com/acme/widget/issues/7"})
    assert not r.is_error and "Crash" in r.content and "install the 2.1 wheel" in r.content
    assert seen == [
        "https://api.github.com/repos/acme/widget/issues/7",
        "https://api.github.com/repos/acme/widget/issues/7/comments",
    ]


def test_binary_and_failing_pages_give_stable_codes(box):
    ctx = make_ctx(box, net=lambda u, a, n: fr.Fetched(200, "application/zip", b"PK"))
    assert (
        call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"}).code == "not_text"
    )
    ctx = make_ctx(box, net=lambda u, a, n: fr.Fetched(429, "text/plain", b""))
    assert (
        call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"}).code
        == "rate_limited"
    )

    def boom(u, a, n):
        raise fr.FetchError(fr.CODE_UNREACHABLE)

    ctx = make_ctx(box, net=boom)
    assert (
        call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"}).code
        == "unreachable"
    )


# =========================================================================== 结果闭集与降级
def test_results_are_a_bounded_closed_shape(box):
    items = [
        {
            "title": "T" * 500,
            "html_url": f"https://github.com/acme/widget/issues/{i}",
            "state": "open",
            "body": ("long " * 400) + SECRET,
        }
        for i in range(1, 11)
    ] + [{"title": "off-site", "html_url": "https://evil.example/x", "body": "x"}]
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=Net(items=items))
    body = json.loads(call(ctx, "search_fix_references", {"package": "widget"}).content)
    assert 0 < len(body["results"]) <= fr.TOTAL_RESULTS
    for hit in body["results"]:
        assert set(hit) == {"source", "title", "url", "snippet"}
        assert (
            len(hit["snippet"]) <= fr.SNIPPET_MAX_CHARS and len(hit["title"]) <= fr.TITLE_MAX_CHARS
        )
        assert "CANARY" not in json.dumps(hit) and fr.url_refusal(hit["url"]) is None
    assert {h["source"] for h in body["results"]} <= {
        fr.SOURCE_PYPI,
        fr.SOURCE_GITHUB,
        fr.SOURCE_CONDA,
    }


def test_rate_limit_degrades_one_source_and_is_not_cached(box):
    net = Net(github_status=403)
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    body = json.loads(call(ctx, "search_fix_references", {"package": "widget"}).content)
    assert body["sources"][fr.SOURCE_GITHUB] == fr.STATUS_RATE_LIMITED
    assert any(h["source"] == fr.SOURCE_PYPI for h in body["results"])
    cached = list((box.data / "cache" / "reference_lookup").glob("*.json"))
    assert len(cached) == 1, "只有成功的 PyPI 那条进缓存，被限流的不缓存"


def test_project_urls_are_untrusted_input():
    good = {"project_urls": {"Source": "https://github.com/acme/widget.git"}}
    assert fr.repo_of_pypi(good) == ("acme", "widget")
    for bad in (
        {"project_urls": {"Source": "https://github.com.evil.example/acme/widget"}},
        {"project_urls": {"Source": "https://github.com/../etc"}},
        {"project_urls": {"Source": "http://github.com/acme/widget"}},
        {"project_urls": {"Source": "https://github.com/acme/wid get"}},
        {"project_urls": {"Source": "https://github.com/acme/widget?q=1&repo:x/y"}},
        {"project_urls": "nope"},
        None,
    ):
        got = fr.repo_of_pypi(bad)
        assert got is None or got == ("acme", "widget"), (bad, got)
    assert fr.repo_of_pypi({"project_urls": {"Source": "https://github.com/../etc"}}) is None


def test_github_q_is_bounded():
    url = fr.github_search_url("o", "r", "word " * 200)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["q"][0]
    assert len(q) <= fr.GITHUB_Q_MAX and q.endswith("repo:o/r is:issue")


# =========================================================================== 缓存
def test_cache_is_keyed_by_hash_and_holds_no_query_text(box):
    net = Net()
    ctx = make_ctx(box, report=report_with(leaky_trace(box)), net=net)
    call(ctx, "search_fix_references", {"package": "widget"})
    n = len(net.requests)
    call(ctx, "search_fix_references", {"package": "widget"})
    assert len(net.requests) == n, "一小时内同样的查询不再出站"
    files = list((box.data / "cache" / "reference_lookup").glob("*"))
    assert files
    for f in files:
        assert f.name.removesuffix(".json").isalnum() and len(f.name) == 69
        text = f.read_text(encoding="utf-8")
        assert "DLL load failed" not in text and "ImportError" not in text and "CANARY" not in text
    # 过期后重新出站
    ctx.reference_lookup = fr.LookupHooks(fetcher=net, now=lambda: 1000.0 + fr.CACHE_TTL_S + 1)
    call(ctx, "search_fix_references", {"package": "widget"})
    assert len(net.requests) > n


def test_cache_key_does_not_contain_the_line():
    k = fr.cache_key(fr.SOURCE_GITHUB, "widget", "ImportError: boom")
    assert "boom" not in k and "widget" not in k and len(k) == 64
    assert k != fr.cache_key(fr.SOURCE_GITHUB, "widget", "ImportError: other")
    assert k != fr.cache_key(fr.SOURCE_CONDA, "widget", "ImportError: boom")


# =========================================================================== 只读
def test_lookup_does_not_invalidate_verification_or_count_as_a_change(box):
    ctx = make_ctx(box, report=report_with(leaky_trace(box)))
    ctx.verification = {"ok": True, "fresh": 1}
    call(ctx, "search_fix_references", {"package": "widget"})
    call(ctx, "read_reference", {"url": "https://pypi.org/project/widget/"})
    assert ctx.verification == {"ok": True, "fresh": 1}
    assert ctx.changes_attempted == 0 and ctx.changes_since_try == []


def test_registry_shape():
    for name in ("search_fix_references", "read_reference"):
        t = REGISTRY[name]
        assert t.tier == "outward" and t.waits_for_user
        assert t.schema["additionalProperties"] is False
    assert set(REGISTRY["search_fix_references"].schema["properties"]) == {"package", "error_code"}
    assert set(REGISTRY["read_reference"].schema["properties"]) == {"url"}
    assert ref_tools.REFERENCE_TOOLS


def test_both_tools_belong_to_the_diagnose_step():
    from tavotto.engine.fixtools import STAGE_OF_TOOL

    assert STAGE_OF_TOOL["search_fix_references"] == "diagnose" == STAGE_OF_TOOL["read_reference"]


# =========================================================================== 引号内的值（维护者 11-30）
COLUMN = "patient_blood_pressure_2026"
PRIVATE = "Dr. Zhao's cohort"


@pytest.mark.parametrize(
    "line",
    [
        f"KeyError: '{COLUMN}'",
        f'KeyError: "{COLUMN}"',
        f"KeyError: `{COLUMN}`",
        f"ValueError: could not convert string to float: '{PRIVATE}'",
        f"KeyError: '{COLUMN}",  # 引号没闭合
        f"ModuleNotFoundError: No module named 'x' while reading '{COLUMN}'",
    ],
)
def test_quoted_values_never_leave(box, line):
    assert COLUMN in line or "Zhao" in line
    out = fr.sanitize_line(line)
    assert COLUMN not in out and "Zhao" not in out and "cohort" not in out, out
    net = Net()
    trace = 'Traceback (most recent call last):\n  File "a.py", line 1\n' + line + "\n"
    ctx = make_ctx(box, report=report_with(trace), net=net)
    res = call(ctx, "search_fix_references", {"package": "widget"})
    assert not res.is_error, res.content
    seen = "\n".join(sent_bytes(net) + [c["summary"] for c in ctx.ask.cards] + [res.content])
    assert COLUMN not in seen and "Zhao" not in seen and "cohort" not in seen


def test_apostrophes_inside_words_do_not_hide_a_quoted_value():
    out = fr.sanitize_line(f"OSError: can't open '{COLUMN}'")
    assert COLUMN not in out and "can't open" in out


@pytest.mark.parametrize("quote", ["'", '"', "`"])
def test_missing_module_name_is_the_one_exception(box, quote):
    line = f"ModuleNotFoundError: No module named {quote}scipy.special._ufuncs{quote}"
    assert fr.sanitize_line(line) == line
    net = Net()
    trace = line + "\n"
    ctx = make_ctx(box, report=report_with(trace), net=net)
    call(ctx, "search_fix_references", {"package": "scipy"})
    assert any("scipy.special._ufuncs" in urllib.parse.unquote_plus(u) for u in net.requests)
    other = f"KeyError: No module named {quote}scipy{quote}"
    assert "scipy" not in fr.sanitize_line(other)


# =========================================================================== 同意粒度：行变了就再问
def test_a_new_line_asks_again_and_the_card_shows_the_new_text(box):
    state = {"trace": "ImportError: DLL load failed while importing _widget\n"}
    net = Net()
    ctx = make_ctx(box, report=report_with(state["trace"]), net=net)
    report = {"v": report_with(state["trace"])}
    ctx.report = lambda: report["v"]
    call(ctx, "search_fix_references", {"package": "widget"})
    call(ctx, "search_fix_references", {"package": "widget"})
    assert len(ctx.ask.cards) == 1
    report["v"] = report_with("RuntimeError: numpy.core.multiarray failed to import\n")
    call(ctx, "search_fix_references", {"package": "widget"})
    assert len(ctx.ask.cards) == 2
    assert "numpy.core.multiarray failed to import" in ctx.ask.cards[1]["summary"]
    assert "without asking again" not in ctx.ask.cards[1]["summary"]
    call(ctx, "search_fix_references", {"package": "other"})  # 同一行、另一个包也是新组合
    assert len(ctx.ask.cards) == 3


def test_declining_a_new_line_sends_nothing_new(box):
    net = Net()
    report = {"v": report_with("ImportError: first problem here\n")}
    ctx = make_ctx(box, report=report["v"], net=net)
    ctx.report = lambda: report["v"]
    call(ctx, "search_fix_references", {"package": "widget"})
    sent = len(net.requests)
    report["v"] = report_with("ImportError: second problem here\n")
    ctx.ask.answer = "no"
    r = call(ctx, "search_fix_references", {"package": "widget"})
    assert r.code == "needs_approval" and len(net.requests) == sent
