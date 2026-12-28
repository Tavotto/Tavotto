"""线上内容：不随应用更新的界面内容，签名后放在官网，应用验签、缓存，取不到就用内置的那一份。

两节：`pro_list`（Pro 页「包含什么」那张表的名称、一句说明与顺序）；`recommend`（数据出图：用户选了看图目的后哪几种画法排前面、
以及「为什么不是这张」的文字，可缺）。

* **只是内容，不是代码，也不是权限**：某项功能有没有只问 `license.has`；图标与演示从前端内置的里选。
* 信封、验签、公钥与 HTTPS 出口都是 `journalremote` 的那一套，靠 `kind` 区分用途。
* 一份内容整份采信或整份作废；作废时缓存原样不动。`rev` 不得低于接受过的最高值。
* 这一版应用不认识的功能键、要求更高版本的项**不显示**：旧版里没有入口，列出来用户也找不到。
* 推荐顺序能动什么由 `ai_data_purpose.usable_order` 把关：能不能画、没选目的时的顺序、统计核对都不受线上内容影响。
* 请求只在打开 Pro 页或看到数据出图的备选时发，成功后一天内不再发；是一次不带任何参数与标识的 GET。

看护：`tests/test_online_content.py`。
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import unicodedata

from . import atomicio, config, journalremote, license as engine_license, updater
from .journalremote import RemoteCatalogError

LOG = logging.getLogger(__name__)

KIND = "tavotto-online-content"
SCHEMA = 1
FILE_NAME = "content.signed.json"
#: (中国站, 海外)。先后与期刊目录用同一个「大陆环境」判据
URLS: tuple[str, str] = (
    "https://tavotto.cn/app-content/",
    "https://www.tavotto.com/app-content/",
)
SYNC_INTERVAL_S = 24 * 3600
RETRY_AFTER_FAILURE_S = 3600
MAX_BYTES = 256 << 10
MAX_ITEMS = 24
MAX_NAME = 60
MAX_LINE = 120
MAX_REASON = 160
MAX_TIERS = 8
MAX_CODES = 32
#: 每一项至少要有的语言；其余语言缺了，内置项用应用里的译文，新项用英文
REQUIRED_LOCALES = ("zh-CN", "en-US")

_ID_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9]{0,31}")
_KEY_RE = re.compile(r"[a-z][a-z0-9-]{0,47}")
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,47}")
_PLACEHOLDER_RE = re.compile(r"\{\{(.*?)\}\}")
_LOCALE_RE = re.compile(r"[a-z]{2,3}-[A-Z]{2}")
_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
_ITEM_KEYS = frozenset({"id", "feature", "icon", "demo", "min_app", "text"})
_LOCK = threading.Lock()


def disabled() -> bool:
    raw = (os.environ.get("TAVOTTO_NO_ONLINE_CONTENT") or "").strip().lower()
    return raw not in ("", "0", "false", "no")


def _dir():
    return config.data_dir() / "online-content"


def _bad(msg: str) -> RemoteCatalogError:
    return RemoteCatalogError("index_invalid", msg)


def _is_text(v: object, cap: int) -> bool:
    """单行可见文字。不用 `isprintable`：它连法语里的不换行空格都拒。"""
    return (
        isinstance(v, str)
        and 0 < len(v.strip())
        and len(v) <= cap
        and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in v)
    )


def _check_item(it: object) -> None:
    if not isinstance(it, dict) or not {"id", "feature", "icon", "text"} <= set(it) <= _ITEM_KEYS:
        raise _bad("条目的字段不对")
    if not isinstance(it["id"], str) or not _ID_RE.fullmatch(it["id"]):
        raise _bad("条目 id 不合法")
    for k in ("feature", "icon", "demo"):
        if k in it and (not isinstance(it[k], str) or not _KEY_RE.fullmatch(it[k])):
            raise _bad(f"{k} 不合法")
    if "min_app" in it and (
        not isinstance(it["min_app"], str) or not _VERSION_RE.fullmatch(it["min_app"])
    ):
        raise _bad("min_app 不是版本号")
    text = it["text"]
    if not isinstance(text, dict) or any(loc not in text for loc in REQUIRED_LOCALES):
        raise _bad("缺必需的语言")
    for loc, t in text.items():
        if (
            not _LOCALE_RE.fullmatch(loc)
            or not isinstance(t, dict)
            or set(t) != {"name", "line"}
            or not _is_text(t["name"], MAX_NAME)
            or not _is_text(t["line"], MAX_LINE)
        ):
            raise _bad("文字不合法")


def _is_code(v: object) -> bool:
    return isinstance(v, str) and _CODE_RE.fullmatch(v) is not None


def _check_recommend(rec: object) -> None:
    if not isinstance(rec, dict) or set(rec) != {"order", "why_not"}:
        raise _bad("recommend 的字段不对")
    order, why = rec["order"], rec["why_not"]
    if not isinstance(order, dict) or not isinstance(why, dict):
        raise _bad("recommend 的字段不对")
    for purpose, tiers in order.items():
        if not _is_code(purpose) or not isinstance(tiers, list) or not 0 < len(tiers) <= MAX_TIERS:
            raise _bad("推荐顺序不合法")
        if not all(isinstance(t, list) and t and all(map(_is_code, t)) for t in tiers):
            raise _bad("推荐顺序不合法")
        codes = [c for t in tiers for c in t]
        if len(codes) > MAX_CODES or len(set(codes)) != len(codes):
            raise _bad("推荐顺序里有重复的画法")
    for reason, text in why.items():
        if (
            not _is_code(reason)
            or not isinstance(text, dict)
            or any(loc not in text for loc in REQUIRED_LOCALES)
        ):
            raise _bad("推荐理由缺必需的语言")
        for loc, t in text.items():
            if not _LOCALE_RE.fullmatch(loc) or not _is_text(t, MAX_REASON):
                raise _bad("推荐理由的文字不合法")
            if set(_PLACEHOLDER_RE.findall(t)) - {"purpose"}:
                raise _bad("推荐理由里有不认识的占位")


def parse(raw: bytes) -> dict:
    """验签 + 整份校验。"""
    return check(journalremote.open_envelope(raw))


def check(doc: object) -> dict:
    """不认识的**节**忽略（以后加节不影响旧版），认识的节有一处不对就整份作废。"""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("kind") != KIND:
        raise _bad("schema / kind 不对")
    rev = doc.get("rev")
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        raise _bad("rev 必须是正整数")
    items = doc.get("pro_list")
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        raise _bad("pro_list 不合法")
    for it in items:
        _check_item(it)
    if len({it["id"] for it in items}) != len(items):
        raise _bad("条目 id 重复")
    if "recommend" in doc:
        _check_recommend(doc["recommend"])
    return doc


def _state() -> dict:
    return journalremote._read_json(_dir() / "state.json")


def _cached() -> dict | None:
    try:
        return parse((_dir() / FILE_NAME).read_bytes())
    except (OSError, RemoteCatalogError):
        return None


def _due(now: float) -> bool:
    st = _state()
    last = st.get("last_attempt")
    if not isinstance(last, int | float) or last > now:
        return True
    return now - last >= (SYNC_INTERVAL_S if st.get("ok") is True else RETRY_AFTER_FAILURE_S)


def refresh(ui_locale: str | None = None, now: float | None = None, *, pro: bool = True) -> None:
    """到点才取一次。**永不抛**；失败时缓存原样不动。`pro` = 为 Pro 页取，Pro 入口没开就不取。"""
    now = time.time() if now is None else now
    if disabled() or (pro and not engine_license.enabled()):
        return
    with _LOCK:
        if not _due(now):
            return
        from . import contactsend  # 延后：「大陆环境」判据只有这一处

        cached = _cached()
        seen = _state().get("max_rev")
        floor = max(cached["rev"] if cached else 0, seen if isinstance(seen, int) else 0)
        ok = False
        for base in URLS if contactsend.region_is_cn(ui_locale) else reversed(URLS):
            try:
                status, raw = journalremote._request("GET", base + FILE_NAME, MAX_BYTES, {})
                if status != 200:
                    raise RemoteCatalogError("server_error", f"HTTP {status}")
                doc = parse(raw)
                if doc["rev"] < floor:
                    raise RemoteCatalogError("rev_rollback")
                _dir().mkdir(parents=True, exist_ok=True)
                atomicio.write_bytes(_dir() / FILE_NAME, raw)
                floor, ok = doc["rev"], True
                break
            except RemoteCatalogError as exc:
                LOG.info("线上内容未生效（%s）", exc.code)
            except OSError as exc:
                LOG.info("线上内容写不下: %s", type(exc).__name__)
        try:
            _dir().mkdir(parents=True, exist_ok=True)
            atomicio.write_json(
                _dir() / "state.json", {"last_attempt": now, "ok": ok, "max_rev": floor}
            )
        except OSError as exc:
            LOG.info("线上内容状态写不下: %s", type(exc).__name__)


def pro_list(ui_locale: str | None = None) -> list[dict] | None:
    """这一版应用该显示的 Pro 列表；没有可用的线上内容回 None（前端用内置的）。只读本地。

    `text` 是这种语言的文字，没有就是 None；`fallback` 是英文，给应用里也没有译文的新项用。"""
    doc = None if disabled() else _cached()
    if doc is None:
        return None
    here = updater.parse_version(updater.current_version())
    out = [
        {
            "id": it["id"],
            "feature": it["feature"],
            "icon": it["icon"],
            "demo": it.get("demo"),
            "text": it["text"].get(ui_locale),
            "fallback": it["text"]["en-US"],
        }
        for it in doc["pro_list"]
        if it["feature"] in engine_license.FEATURES
        and updater.parse_version(it.get("min_app", "0.0.0")) <= here
    ]
    return out or None


def _recommend() -> tuple[int, dict] | None:
    doc = None if disabled() else _cached()
    rec = doc.get("recommend") if doc else None
    return (doc["rev"], rec) if doc and rec else None


def recommend_order() -> tuple[int, dict[str, list[list[str]]]] | None:
    """`(rev, 目的 → 从前到后的几档画法)`；没有 = None（用内置的）。只读本地；能不能用由 `ai_data_purpose.usable_order` 定。"""
    got = _recommend()
    return (got[0], got[1]["order"]) if got and got[1]["order"] else None


def why_not_texts(ui_locale: str | None = None) -> dict[str, str]:
    """原因码 → 这种语言的文字；没有这种语言的不给（前端用应用里的译文）。只读本地。"""
    got = _recommend()
    return {k: t[ui_locale] for k, t in got[1]["why_not"].items() if ui_locale in t} if got else {}
