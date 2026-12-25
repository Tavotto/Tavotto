"""桌面壳的多语言：Rust 侧文案表、启动/失败页、以及新命令的 ACL 三处同步。

为什么这些要用 Python 测：

* **两侧同源的看护得站在两侧之外。** 菜单文案在 `src-tauri/src/i18n.rs` 里
  另有一份（Rust 在 webview 起来之前就要建菜单，那时没有 i18next）。Rust 的
  单测只能证明「这份表自己是齐的」，证明不了「它和界面说的是同一件事」——
  菜单写 Undo、界面写 Revert 是两侧各自都绿的坏法。
* **`#[tauri::command]` 的 ACL 漏配是静默失败**（CLAUDE.md 记着 reveal_export
  那次：invoke 被直接拒，界面上就是「点了没反应」）。三处声明必须同时在。
* **启动画面与失败页不在前端的构建里**：它们是 `tauri://` 源下的静态 HTML，
  漏翻不会被 `pnpm i18n:check` 看见。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.support.rustsrc import (
    allow_permission,
    capability_permissions,
    handler_commands,
    manifest_commands,
    tauri_commands,
)
from tests.support.shellhtml import inline_script

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"
I18N_RS = TAURI / "src" / "i18n.rs"
LOCALES = ROOT / "web" / "src" / "i18n" / "locales"

pytestmark = pytest.mark.skipif(
    not I18N_RS.is_file(), reason="没有 src-tauri/（wheel/sdist 里不含桌面壳）"
)

CJK = re.compile(r"[一-鿿]")


def _rs() -> str:
    return I18N_RS.read_text(encoding="utf-8")


# 字段值只有两种写法：字符串字面量，或 `concat!(…)`——里面只许有字符串字面量与 build.rs 从
# 品牌常量注入的 `env!("TAVOTTO_DISPLAY_NAME")`（应用名：正式版就是产品名，测试版 `Tavotto Beta`，ADR 0234）。别的写法读不出确切文案，当场报错，不猜。
_LIT = r'"((?:[^"\\]|\\.)*)"'
_BRAND_ENV = 'env!("TAVOTTO_DISPLAY_NAME")'
_FIELD = re.compile(r"^\s{4}(\w+):\s*(concat!\((?:[^()]|\([^()]*\))*\)|" + _LIT + r")\s*,", re.M)
BRAND = object()  # 占位：此处是注入的产品名


def _table_parts(name: str) -> dict[str, list]:
    """从 `const ZH: ShellText = ShellText { ... };` 里抠出字段 → 片段（字符串 / `BRAND`）。"""
    src = _rs()
    start = src.index(f"const {name}: ShellText = ShellText {{")
    body = src[start : src.index("\n};", start)]
    out: dict[str, list] = {}
    for m in _FIELD.finditer(body):
        if m.group(3) is not None:
            out[m.group(1)] = [m.group(3)]
            continue
        inner = m.group(2)[len("concat!(") : -1]
        parts: list = []
        for tok in re.finditer(_LIT + r"|(" + re.escape(_BRAND_ENV) + r")|([^\s,])", inner):
            assert tok.group(3) is None, (
                f"{name}.{m.group(1)} 的 concat! 里有读不懂的东西：{inner!r}"
            )
            parts.append(BRAND if tok.group(2) else tok.group(1))
        out[m.group(1)] = parts
    return out


def _table(name: str) -> dict[str, str]:
    """字段 → 用户最终看到的文案（注入的产品名按品牌常量展开）。"""
    from tavotto.engine import brand

    return {
        k: "".join(brand.PRODUCT_NAME if p is BRAND else p for p in parts)
        for k, parts in _table_parts(name).items()
    }


def _struct_fields() -> list[str]:
    src = _rs()
    start = src.index("pub struct ShellText {")
    body = src[start : src.index("\n}", start)]
    return re.findall(r"^\s{4}pub (\w+): &'static str,", body, re.M)


def _web(locale: str, ns: str) -> dict:
    return json.loads((LOCALES / locale / f"{ns}.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Rust 侧的两张表
# --------------------------------------------------------------------------- #


def test_both_tables_cover_every_field():
    fields = set(_struct_fields())
    assert fields, "没解析出 ShellText 的字段——解析逻辑跟着源码走样了"
    for name in ("ZH", "EN"):
        assert set(_table(name)) == fields, f"{name} 的字段与 ShellText 对不上"


def test_english_table_has_no_chinese():
    leftovers = {k: v for k, v in _table("EN").items() if CJK.search(v)}
    assert not leftovers, f"英文文案里还留着中文：{leftovers}"


def test_interpolation_placeholders_match_across_languages():
    """`{path}` / `{status}` / `{tail}` 两边必须一样，替换靠的就是它们。"""
    zh, en = _table("ZH"), _table("EN")
    for key in zh:
        a = set(re.findall(r"\{(\w+)\}", zh[key]))
        b = set(re.findall(r"\{(\w+)\}", en[key]))
        assert a == b, f"{key} 的占位符不一致：zh={a} en={b}"


# --------------------------------------------------------------------------- #
# 与界面说同一件事
# --------------------------------------------------------------------------- #

# Rust 字段 → 前端 (命名空间, 点分 key)。菜单项后面的省略号不参与比较；
# 大小写也不比——macOS 菜单是 Title Case（Zoom In），界面是句首大写（Zoom in），
# 那是各自平台的写法，不是两个词。
SHARED_WITH_UI = {
    "edit_undo": ("workspace", "topbar.undo"),
    "edit_redo": ("workspace", "topbar.redo"),
    "file_export": ("workspace", "topbar.export"),
    "edit_duplicate": ("workspace", "quickEdit.duplicate"),
    "edit_delete": ("common", "actions.delete"),
    "align_left": ("inspector", "alignMode.left"),
    "align_hcenter": ("inspector", "alignMode.hcenter"),
    "align_right": ("inspector", "alignMode.right"),
    "align_top": ("inspector", "alignMode.top"),
    "align_vcenter": ("inspector", "alignMode.vcenter"),
    "align_bottom": ("inspector", "alignMode.bottom"),
    "align_hdist": ("inspector", "alignMode.hdist"),
    "align_vdist": ("inspector", "alignMode.vdist"),
    "view_zoom_in": ("workspace", "topbar.zoomIn"),
    "view_zoom_out": ("workspace", "topbar.zoomOut"),
    "view_fit": ("workspace", "topbar.fitCanvas"),
    "help_shortcuts": ("workspace", "topbar.shortcutHelp"),
    "help_diagnostics": ("dialogs", "settings.about.exportBundle"),
}


def test_menu_uses_the_four_ui_nouns():
    """
    界面名词只有四个：项目 / 排版 / 画布 / 项目包。「文档」「画布文件」是旧词——
    菜单文案在 Rust 里，前端的名词检查扫不到这里，所以在这里单独看住。
    `help_docs`（使用文档）指的是帮助手册，不是那个旧词，豁免。
    """
    old = {
        k: v
        for k, v in _table("ZH").items()
        if k != "help_docs" and ("文档" in v or "画布文件" in v)
    }
    assert not old, f"菜单里还有旧名词：{old}"
    old_en = {
        k: v
        for k, v in _table("EN").items()
        if k != "help_docs" and re.search(r"\bdocuments?\b|canvas files?", v, re.I)
    }
    assert not old_en, f"英文菜单里还有旧名词：{old_en}"


def _dig(node: dict, dotted: str) -> str:
    for part in dotted.split("."):
        node = node[part]
    assert isinstance(node, str)
    return node


@pytest.mark.parametrize("locale,table", [("zh-CN", "ZH"), ("en-US", "EN")])
def test_menu_and_ui_agree_on_shared_actions(locale: str, table: str):
    rs = _table(table)
    for field, (ns, key) in SHARED_WITH_UI.items():
        menu = rs[field].rstrip("…").strip()
        ui = _dig(_web(locale, ns), key).rstrip("…").strip()
        assert menu.casefold() == ui.casefold(), (
            f"{locale} 的「{field}」菜单写「{menu}」、界面写「{ui}」"
        )


# --------------------------------------------------------------------------- #
# 启动画面 / 失败页
# --------------------------------------------------------------------------- #

SHELL_PAGES = ["splash.html", "error.html", "connect.html", "page-failed.html"]


@pytest.mark.parametrize("page", SHELL_PAGES)
def test_shell_page_carries_both_languages(page: str):
    """两份文案都内联在页面里，键集合一致，英文那份不带中文。"""
    text = (TAURI / "shell" / page).read_text(encoding="utf-8")
    assert "'zh-CN':" in text and "'en-US':" in text, f"{page} 没有内联两种语言"

    def block(tag: str) -> dict[str, str]:
        # 两张页面一个写成单行、一个写成多行，按花括号配平截，别按缩进猜
        start = text.index(f"'{tag}': {{") + len(f"'{tag}': ")
        depth, end = 0, start
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        body = text[start : end + 1]
        return {m.group(1): m.group(2) for m in re.finditer(r"(\w+): '((?:[^'\\]|\\.)*)'", body)}

    zh, en = block("zh-CN"), block("en-US")
    assert zh and set(zh) == set(en), f"{page} 两种语言的条目对不上：{set(zh) ^ set(en)}"
    bad = {k: v for k, v in en.items() if CJK.search(v)}
    assert not bad, f"{page} 的英文文案里还留着中文：{bad}"


@pytest.mark.parametrize("page", SHELL_PAGES)
def test_shell_page_normalizes_locale_the_same_way(page: str):
    """
    语言来源三档：壳带来的 `?lang=` > 系统语言 > zh-CN；页面文案只有中、英两份，
    二档九门（以及任何没有自己那份文案的语言）显示英文——不是 `STRINGS[locale]` 取成
    `undefined`、整页脚本在第一行文案处抛错。
    """
    text = (TAURI / "shell" / page).read_text(encoding="utf-8")
    assert "q.get('lang')" in text, f"{page} 没有认壳带过来的 ?lang="
    assert "navigator.language" in text, f"{page} 没有系统语言这一档回退"
    assert "const shown = STRINGS[locale] ? locale : 'en-US'" in text, f"{page} 没有退回英文文案"
    # 文案、窗口按钮、lang 属性都按实际显示的那份取；只有 `locale` 本身（如 uiLang）才是用户的语言
    assert not re.search(r"\b(?:STRINGS|WINCTL)\[locale\](?! \?)", text), (
        f"{page} 还在用 locale 直接索引文案表：二档语言会取到 undefined"
    )
    assert "document.documentElement.lang = shown" in text


# --------------------------------------------------------------------------- #
# 语言标签规范化：严格同源（前端 normalizeLocale ↔ 壳 normalize ↔ 壳页面 pick() ↔
# 后端 normalize_ui_locale），各侧都与同一份向量表比
# --------------------------------------------------------------------------- #

LOCALE_VECTORS = ROOT / "tests" / "golden" / "ui_locale_vectors.json"
LOCALE_TS = ROOT / "web" / "src" / "i18n" / "locale.ts"


def _vectors() -> dict:
    return json.loads(LOCALE_VECTORS.read_text(encoding="utf-8"))


def _pick_source(page: str) -> str:
    """页面里 `const pick = (tag) => { … }` 那一段（按花括号配平截）。"""
    text = (TAURI / "shell" / page).read_text(encoding="utf-8")
    head = "const pick = (tag) => {"
    assert text.count(head) == 1, f"{page} 里 pick() 的写法变了（或不止一个）"
    start = text.index(head)
    depth = 0
    for i in range(start + len(head) - 1, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    raise AssertionError(f"{page} 的 pick() 花括号没配平")


def test_locale_vectors_cover_every_locale_and_branch():
    """向量表本身不能退化：十一门都要作为期望值出现，中文三条分支与「认不出」都要有。"""
    g = _vectors()
    ts = LOCALE_TS.read_text(encoding="utf-8")
    names = []
    for const in ("PRIMARY_LOCALES", "SECONDARY_LOCALES"):
        m = re.search(rf"export const {const} = \[([^\]]*)\] as const", ts)
        assert m, f"locale.ts 里找不到 {const}"
        names += re.findall(r"'([\w-]+)'", m.group(1))
    assert g["locales"] == names, "向量表的语言名单与前端 SUPPORTED_LOCALES 不一致"
    want = {w for _, w in g["vectors"]}
    assert set(g["locales"]) <= want, f"这些语言没有一条向量：{set(g['locales']) - want}"
    assert None in want
    zh = {t: w for t, w in g["vectors"] if t.strip().lower().startswith("zh")}
    # Hans 压过台港澳地区、Hant 压过 CN、台港澳三地都在
    assert zh.get("zh-Hans-TW") == "zh-CN" and zh.get("zh-Hant-CN") == "zh-TW"
    assert {zh.get("zh-TW"), zh.get("zh-HK"), zh.get("zh-MO")} == {"zh-TW"}
    tags = [t for t, _ in g["vectors"]]
    assert len(tags) == len(set(tags)), "向量表里有重复的标签"


def test_rust_normalize_is_checked_against_the_vectors():
    """
    Rust 那一侧的比对在 `i18n.rs` 的单测里（`cargo test`）；这里只看那条单测真的读的是这份
    向量表，以及 `Locale::tag` 的名单与前端相同——Python 跑不了 Rust，但能看住它别悄悄换源。
    """
    src = _rs()
    code = "\n".join(line.split("//")[0] for line in src.splitlines())
    assert 'include_str!("../../tests/golden/ui_locale_vectors.json")' in code
    body = src[src.index("pub fn tag(self)") :]
    body = body[: body.index("\n    }\n")]
    tags = re.findall(r'Locale::\w+ => "([\w-]+)"', body)
    assert tags == _vectors()["locales"], "Locale::tag 的名单与前端 SUPPORTED_LOCALES 不一致"


def test_backend_normalize_agrees_with_the_vectors():
    from tavotto.engine.locales import UI_LOCALES, normalize_ui_locale

    g = _vectors()
    assert list(UI_LOCALES) == g["locales"]
    bad = [(t, w, normalize_ui_locale(t)) for t, w in g["vectors"] if normalize_ui_locale(t) != w]
    assert not bad, f"engine/locales.py 与向量表不一致：{bad}"


def test_shell_pages_share_one_pick():
    """四张壳页面的 pick() 逐字相同：改一张忘了另外几张，就是「启动画面英文、失败页中文」。"""
    sources = {page: _pick_source(page) for page in SHELL_PAGES}
    first = sources[SHELL_PAGES[0]]
    for page, src in sources.items():
        assert src == first, f"{page} 的 pick() 与 {SHELL_PAGES[0]} 不一样"


@pytest.fixture(scope="module")
def node() -> str:
    exe = shutil.which("node")
    if exe is None:
        pytest.skip("没有 node")
    return exe


def _run_node(node: str, script: str, *flags: str) -> object:
    out = subprocess.run(
        [node, *flags, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_shell_script_is_taken_from_markup_and_never_combined_with_another_script():
    body = "if (a < b && c) show('a&amp;b')"
    page = f'<!-- <script>old()</script> --><SCRIPT type="text/javascript">{body}</SCRIPT>'
    assert inline_script(page) == body
    for invalid in (
        '<script src="other.js"></script>',
        "<script> ",
        page + "<script>other()</script>",
    ):
        with pytest.raises(AssertionError):
            inline_script(invalid)


@pytest.mark.parametrize("lang", ["en-US", "zh-CN", "fr-FR"])
def test_splash_reports_a_stalled_navigation_without_restarting_or_reloading(node, lang):
    page = (TAURI / "shell" / "splash.html").read_text(encoding="utf-8")
    body = inline_script(page)
    # The old splash is still alive until the main HTML commits. No login,
    # navigation, reload or process-control primitive is present in this harness.
    result = _run_node(
        node,
        """
const window = {};
const label = {dataset:{}};
const document = {documentElement: {}, getElementById(id) {
  if (id !== 'booting') throw new Error(id);
  return label;
}};
const timers = new Map();
function setTimeout(fn, delay) { timers.set(fn, delay); return fn; }
function clearTimeout(fn) { timers.delete(fn); }
const location = {search: '?lang=' + """
        + json.dumps(lang)
        + "};\n"
        + body
        + """
const start = label.textContent;
window.setInstallWait(true);
const before = timers.size;
window.showOpening();
const opening = label.textContent;
const delays = [...timers.values()];
for (const fn of [...timers.keys()]) { timers.delete(fn); fn(); }
console.log(JSON.stringify({start, before, opening, delays,
  stalled: label.textContent, locale: document.documentElement.lang,
  marked: 'navigationStalled' in label.dataset, pending: timers.size}));
""",
    )
    assert result["before"] == 0
    assert result["delays"] == [20_000] and result["pending"] == 0
    assert result["locale"] == ("zh-CN" if lang == "zh-CN" else "en-US")
    assert len({result["start"], result["opening"], result["stalled"]}) == 3
    assert result["marked"] and result["stalled"]


@pytest.mark.parametrize("page", SHELL_PAGES)
def test_shell_page_pick_agrees_with_the_vectors(node: str, page: str):
    """真跑页面里的 pick()，逐条与向量表比（判的是行为，不是源码里有没有某个子串）。"""
    g = _vectors()
    script = (
        _pick_source(page)
        + "\nconst vectors = "
        + json.dumps(g["vectors"], ensure_ascii=False)
        + "\nprocess.stdout.write(JSON.stringify(vectors.map(([t]) => pick(t))))\n"
    )
    got = _run_node(node, script)
    bad = [(t, w, r) for (t, w), r in zip(g["vectors"], got, strict=True) if r != w]
    assert not bad, f"{page} 的 pick() 与向量表不一致：{bad}"


def test_frontend_normalize_agrees_with_the_vectors(node: str):
    """前端 `normalizeLocale` 也对一遍同一份向量（node 22 直接剥类型跑 .ts；locale.ts 没有 import）。"""
    g = _vectors()
    script = (
        f"const m = await import({json.dumps(LOCALE_TS.as_uri())})\n"
        "const vectors = "
        + json.dumps(g["vectors"], ensure_ascii=False)
        + "\nprocess.stdout.write(JSON.stringify({locales: m.SUPPORTED_LOCALES,"
        " got: vectors.map(([t]) => m.normalizeLocale(t))}))\n"
    )
    # 22.18 起剥类型默认开；显式带上旗标，22.6–22.17 也能跑
    out = _run_node(node, script, "--experimental-strip-types", "--no-warnings")
    assert out["locales"] == g["locales"]
    bad = [(t, w, r) for (t, w), r in zip(g["vectors"], out["got"], strict=True) if r != w]
    assert not bad, f"web/src/i18n/locale.ts 与向量表不一致：{bad}"


def test_error_page_shows_the_raw_message_untranslated():
    """报错原文（sidecar stderr / 平台错误码）要贴进 issue，翻过就对不上日志。"""
    text = (TAURI / "shell" / "error.html").read_text(encoding="utf-8")
    assert "document.getElementById('msg').textContent = msg || s.unknown" in text


# --------------------------------------------------------------------------- #
# 新命令的 ACL 三处同步
# --------------------------------------------------------------------------- #


def test_set_menu_locale_is_declared_in_all_three_places():
    # 三处都读结构（`tests/support/rustsrc.py`）：注释里、无关字符串里写着命令名不算登记
    assert "set_menu_locale" in tauri_commands(), "main.rs 里没有这个 #[tauri::command]"
    assert "set_menu_locale" in manifest_commands(), "build.rs 的 AppManifest::commands 里没有它"
    assert allow_permission("set_menu_locale") in capability_permissions(), "capability 没放行它"
    assert "set_menu_locale" in handler_commands(), "generate_handler 里没有它"


# 菜单项 id / 加速键 / 两种语言下逐项相同：看护在壳里
# （`src-tauri/src/main.rs` 的 `menu_spec` 单测，量的是真正挂上去的项，不是源码里
# 出现过的字符串）；与前端的 id 同源对各自比 `tests/golden/menu_actions.json`。


def test_shell_repo_url_comes_from_the_brand_constant():
    """
    壳的 `REPO_URL` 由 `build.rs` 编译期从 `web/src/lib/brand.ts` 读出注入，壳里不许再有
    手写的仓库地址；`brand.ts` 与 `engine/brand.py` 是同一个地址。
    """
    main_rs = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    assert 'const REPO_URL: &str = env!("TAVOTTO_REPO_URL");' in main_rs
    assert "github.com" not in main_rs, "main.rs 里又手写了仓库地址"
    build_rs = (TAURI / "build.rs").read_text(encoding="utf-8")
    assert '"../web/src/lib/brand.ts"' in build_rs and "TAVOTTO_REPO_URL" in build_rs
    brand_ts = (ROOT / "web" / "src" / "lib" / "brand.ts").read_text(encoding="utf-8")
    (ts,) = re.findall(r"^export const REPO_URL = '([^']+)'$", brand_ts, re.M)
    from tavotto.engine import brand

    assert ts == brand.REPO_URL


def test_ui_sources_never_handwrite_the_repo_url():
    """
    界面与壳里的仓库地址一律取品牌常量（`brand.ts` 及从它派生的常量、壳里 build.rs 注入
    的 `REPO_URL`）。这里扫的是**会进界面的源码**：web/src（用例除外）与 src-tauri/src；
    发行配置（pyproject、tauri.conf.json、Codex 插件清单等）读不到 brand，不在这里。
    """
    brand = ROOT / "web" / "src" / "lib" / "brand.ts"
    roots = [ROOT / "web" / "src", TAURI / "src"]
    hits = []
    for root in roots:
        for f in root.rglob("*"):
            if f.suffix not in {".ts", ".tsx", ".rs"} or f == brand or ".test." in f.name:
                continue
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if "github.com/Tavotto" in line:
                    hits.append(f"{f.relative_to(ROOT)}:{i}")
    assert not hits, f"手写了仓库地址：{hits}"


# --------------------------------------------------------------------------- #
# 壳里的产品名 / 命令名取品牌常量（Codex #702 P1）
# --------------------------------------------------------------------------- #
# 主语：**用户看得见的文案**——`ShellText` 两张表的每个字段值、远程实例窗口的起始页
# `shell/connect.html`。产品名由 build.rs 从 `brand.ts` 的 `PRODUCT_NAME` 注入
# （文案里的应用名是由它派生的 `env!("TAVOTTO_DISPLAY_NAME")`），命令名 / PyPI 包名从 `engine/brand.py` 的
# `DIST_NAME` 注入、经 `connect_page_url` 带给页面（Rust 单测钉 URL）。
# **已知盲区**：`splash.html` / `error.html` / `page-failed.html`、`main.rs` 的窗口标题与关于面板、
# `sidecar.rs` 的打包目录名仍是手写的，这两条不扫它们。


def test_shell_text_never_handwrites_the_product_name():
    from tavotto.engine import brand

    for name in ("ZH", "EN"):
        parts = _table_parts(name)
        handwritten = {
            k: p
            for k, ps in parts.items()
            for p in ps
            if p is not BRAND and brand.PRODUCT_NAME in p
        }
        assert not handwritten, (
            f"{name} 表里手写了产品名，改成 concat!({_BRAND_ENV}, …)：{handwritten}"
        )
        # 反向：注入的那一处真的在——否则整张表不提产品名也是绿的
        assert BRAND in parts["remote_window_title"], parts["remote_window_title"]
        assert BRAND in parts["app_quit"], parts["app_quit"]


def test_the_injected_brand_is_the_brand_constant():
    """build.rs 读的那两行就是品牌常量；`DIST_NAME` 当命令名用，它得真是 `[project.scripts]` 的入口名。"""
    from tavotto.engine import brand

    build_rs = (TAURI / "build.rs").read_text(encoding="utf-8")
    for needle in (
        '"../web/src/lib/brand.ts"',
        '"../src/tavotto/engine/brand.py"',
        '"export const PRODUCT_NAME = \'"',
        '"DIST_NAME = \\""',
        "rustc-env=TAVOTTO_PRODUCT_NAME=",
        "rustc-env=TAVOTTO_DISPLAY_NAME=",
        '"DISPLAY_NAME_BETA = \\""',
        "rustc-env=TAVOTTO_DIST_NAME=",
    ):
        assert needle in build_rs, f"build.rs 里没有 {needle}"
    brand_ts = (ROOT / "web" / "src" / "lib" / "brand.ts").read_text(encoding="utf-8")
    (ts,) = re.findall(r"^export const PRODUCT_NAME = '([^']+)'$", brand_ts, re.M)
    assert ts == brand.PRODUCT_NAME
    # 3.10 没有 tomllib：只读 `[project.scripts]` 这一节的键（到下一个 `[` 节为止）
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (section,) = re.findall(r"^\[project\.scripts\]\n(.*?)(?=^\[)", pyproject, re.M | re.S)
    scripts = re.findall(r"^([\w-]+)\s*=", section, re.M)
    assert brand.DIST_NAME in scripts, scripts


def test_connect_page_never_handwrites_the_brand():
    from tavotto.engine import brand

    html = (TAURI / "shell" / "connect.html").read_text(encoding="utf-8")
    assert brand.PRODUCT_NAME not in html, "connect.html 手写了产品名，文案里写 {product}"
    # 命令名按整词找：错误 code `not_tavotto`（与 remote.rs 同源）里的那段不是文案
    hits = re.findall(rf"(?<![\w-]){re.escape(brand.DIST_NAME)}(?![\w-])", html)
    assert not hits, "connect.html 手写了命令名 / 包名，文案里写 {dist}"
    # 反向：页面真的从壳带来的参数取名字，且文案真的用到了占位符
    assert "q.get('product')" in html and "q.get('dist')" in html
    assert "{product}" in html and "{dist}" in html


def test_macos_info_plist_declares_both_ui_languages():
    """#2868：AppKit 在「文件」菜单里自己加的系统项（Close All / 全部关闭）按 Info.plist 声明的语言本地化；
    不声明 `CFBundleLocalizations` 就全落回英文。壳的两种界面语言都要在里面。Tauri 构建会把 src-tauri/Info.plist 并进应用的 Info.plist。"""
    import plistlib
    from pathlib import Path

    plist = plistlib.loads(
        (Path(__file__).resolve().parents[1] / "src-tauri" / "Info.plist").read_bytes()
    )
    assert {"en", "zh-Hans"} <= set(plist["CFBundleLocalizations"])
