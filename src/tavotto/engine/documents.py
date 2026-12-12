"""项目文档的格式判据 —— schema 版本、结构校验、收纳目录里谁不是用户文档，
以及读回一份文档时的非有限数闸（`loads_document`）。

这里只放**判据**，不放 I/O：落盘一律走 `atomicio`，HTTP 形状留在 `app.py`。
前端的同一套判据在 `web/src/types/document.ts`（`migrateToProject`）与
`web/src/lib/migrate.ts`（`normalizeLayout`）——两侧都只认 schema 2 / 3 / 4，
新增版本必须同时改，否则新版本写出去的文档旧构建打不开。

schema 4 与 schema 3 落在**同一套存储**（同一组目录、同一个列表、同一条版本
历史），只由文档里的 schema 号区分；`validate_document` 按号分派，不另设入口。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

#: 单画布文档（`FigureDocument`）。
SCHEMA_FIGURE = 2
#: 项目文档（`ProjectDocument`，一个项目多张画布）。见 docs/adr/0001。
SCHEMA_PROJECT = 3
#: 含计算图表的项目文档：结构与 3 相同，多出 `chart` / `chartSource` 及其校验。
SCHEMA_CHART_PROJECT = 4
#: 能读能写的 schema 版本。**更高的版本一律拒绝**——旧构建对新字段的语义一无所知，
#: 「尽力打开」等于用旧规则重写用户的新数据。
SUPPORTED_SCHEMAS = (SCHEMA_FIGURE, SCHEMA_PROJECT, SCHEMA_CHART_PROJECT)
#: 本构建能读写的最高版本，与 `SCHEMA_CHART_PROJECT` 严格同源（前端同一判据写
#: `schema > SCHEMA_CURRENT` 判「来自更新的 Tavotto」）。
SCHEMA_CURRENT = SCHEMA_CHART_PROJECT

#: 本构建认识的 `requires` 项（顶层可选字段 `requires: string[]`，ADR 0238）。**现在是空集**。
#: 含不在这里的项、或形状不对（不是字符串数组）的文档一律按「来自更新的 Tavotto」拒绝——同 `schema` 过新，
#: 不「尽力打开」。以后新增可选字段不升 schema、也不进来；只有丢了会让图画错的才进。
#: 严格同源：`web/src/types/document.ts` 的 `KNOWN_REQUIRES`（`tests/test_document_requires.py` 对拍）。
KNOWN_REQUIRES: frozenset[str] = frozenset()

CHART_SOURCE_SCHEMA = 1
CHART_SOURCE_KEYS = frozenset({"schema", "sourceId", "bytesSha256", "sizeBytes", "sceneDigest"})
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")

# ---------------------------------------------------------------------------
# 收纳目录（数据目录 `layouts/` 与项目 `tavottofile/`）里 Tavotto 自己的东西。
#
# **枚举而不是前缀规则。** 「下划线开头 = 内部文件」看着更省事，但画布名会
# 过一遍 `[^\w\-一-鿿]+ → _` 的净化：`（图一）` 会变成 `_图一_`，前缀规则
# 会把它从用户的文档列表里**藏起来**。所以这里只认我们自己创建的那几个名字，
# 新增内部文件时在这张表里加一行——加不了的东西就不该放进收纳目录。
# ---------------------------------------------------------------------------
#: 样式预设的**旧位置**（0.12 之前跨文档共享的样式表就放在收纳目录里）。
#: 现在样式与规范都在 `engine/profilestore.py` 管的用户数据目录 `profiles/` 下，
#: 首次访问时一次性迁走。这个名字仍然留在保留表里：老装机上那份文件可能还在，
#: 而「画布列表 = 对目录 glob("*.json")」——不剔掉的话它会作为一份叫 `_styles`
#: 的画布出现在用户的「打开」列表里，还能被同名画布整个盖掉。
STYLES_FILENAME = "_styles.json"
#: 文档自动保存槽位目录。
AUTOSAVE_DIRNAME = "_autosave"
#: 布局版本时间线目录（旧位置；新写入进项目 `tavottofile/versions/`）。
VERSIONS_DIRNAME = "_versions"

#: 脚本 `input()` 记住的答案（ADR 0099 §四，`engine/scriptanswers.py`）。
SCRIPT_INPUTS_FILENAME = "_script_inputs.json"

#: 收纳目录里**不是用户文档**的 `*.json` 文件名（不含目录，目录本来就不会被
#: `glob("*.json")` 命中）。
RESERVED_DOCUMENT_FILENAMES = frozenset({STYLES_FILENAME, SCRIPT_INPUTS_FILENAME})
RESERVED_DOCUMENT_STEMS = frozenset(Path(n).stem for n in RESERVED_DOCUMENT_FILENAMES)


def is_user_document_stem(stem: str) -> bool:
    """这个文件名（不带扩展名）代表一份用户文档吗？"""
    return stem not in RESERVED_DOCUMENT_STEMS


def require_user_document_stem(stem: str) -> None:
    """文档 API 的入口守卫：撞上 Tavotto 自己的文件名就 409。"""
    if not is_user_document_stem(stem):
        raise DocumentError("reserved_name", "这个名称已被 Tavotto 占用", status=409)


class DocumentError(ValueError):
    """文档结构不合法。`code` 是稳定枚举，给 HTTP 层直接映射。

    `status` 让「载荷本身不合法」（400）与「名字被占用」（409）分开——
    前者要用户改内容，后者要用户改名字，前端的出口完全不同。
    """

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def as_payload(self) -> dict[str, str]:
        return {"error": self.message, "code": self.code}


#: 非有限数的**读侧**入口。写侧是 `atomicio.dumps_json(allow_nan=False)`。
#:
#: 两侧不是两份权威，是**同一条规则的两个边界**——与 ADR 0023 §3.2 里
#: `patchspec` 和 `atomicio` 的关系同形：规则只有一条（NaN / Infinity 不是
#: JSON，浏览器的 `JSON.parse` 读不动），出口有两个，各自要在自己那一侧
#: 响亮地失败。少了读侧这一半，外部工具往 `tavottofile/*.json` 写一个 NaN
#: 之后，后端一路读得动（Python 的 `json.loads` 默认认这三个字面量），
#: 而每一份经过后端交给浏览器的字节都会在 `JSON.parse` 上炸掉——用户看到的
#: 是「这份文档打不开」，磁盘上那个文件看起来好端端的。
#:
#: **code 与写侧刻意不同名。** 两边告诉用户的事不一样：写侧是「你这次保存
#: 没写进去，磁盘上那份一字未动」，读侧是「磁盘上那份是坏的，Tavotto 没有
#: 动它」——用户的下一步动作也不同（改文档 vs 去查是谁写坏了那个文件）。
def _reject_non_finite(literal: str) -> Any:
    raise DocumentError(
        "non_finite_on_disk",
        f"这份排版里含有 {literal}——它不是合法的 JSON，浏览器读不出来（Tavotto 没有改动这个文件）",
    )


def loads_document(data: str | bytes) -> Any:
    """解析一份文档的 JSON —— **读侧唯一的入口**，非有限数在这里被拒。

    `parse_constant` 只在解析器撞见 `NaN` / `Infinity` / `-Infinity` 这三个
    **非标准字面量**时被调用，常规载荷一次都不进这个回调，所以这道闸在热路径
    （版本时间线整份读回）上是零开销的。

    刻意**不**接管 `parse_float`。`1e400` 这类合法 JSON 数字在 Python 里溢出成
    `inf`，而它交到浏览器手上会经过哪一步，要分两条路看清楚——**前端读的
    不一定是磁盘上那份字节**：

    * 原样发字节那条（`app.serve_document`）：浏览器拿到的就是 `1e400` 本身，
      它自己的 `JSON.parse` 同样得到 `Infinity`，两侧一致，没有不对称；
    * 经过 `jsonify` 那条（版本时间线、项目包）：交出去的是**后端重新序列化
      出来的响应**，Flask 默认 `allow_nan=True` 会把 `inf` 写成裸 `Infinity`
      ——那才是真正的不对称，而它归 `app._StrictJSONProvider` 管（响应边界
      `allow_nan=False`），不归这里。

    （这段话第一版写的是「两侧读到的是同一个值」，那是**量错了时刻**：它描述
    的是读文件那一刻，而第二条路上前端根本没读过那个文件。判据一旦看起来对，
    人更会信它说的话。）

    所以这里不套 `parse_float`：那会给每一个浮点数加一层 Python 回调，把整条
    读路径拖慢一大截，换来的那一档已经有别的边界管住了。非有限数照旧过不了
    写侧的 `allow_nan=False`。

    结构判据在 `validate_document`：这里只回答「这段字节能不能变成一份
    所有读者都读得回来的 JSON」。
    """
    return json.loads(data, parse_constant=_reject_non_finite)


def requires_unsupported(raw: Any) -> bool:
    """这份文档的 `requires` 本构建满足不了。缺省 = 满足；其余（含不认识的项、形状不对）= 满足不了。

    与前端 `requiresUnsupported` 同一条规则：拿不准就当作读不了，绝不让旧规则重写用户的新数据。
    """
    if not isinstance(raw, dict) or "requires" not in raw:
        return False
    requires = raw["requires"]
    if not isinstance(requires, list):
        return True
    return any(not isinstance(item, str) or item not in KNOWN_REQUIRES for item in requires)


def _refuse_unsupported_requires(raw: Any) -> None:
    """必需功能满足不了与 schema 过新同一个出口（同一个 code，各处按 `schema_too_new` 归「来自更新的 Tavotto」）。"""
    if requires_unsupported(raw):
        raise DocumentError(
            "schema_too_new", "这份排版用到了更新版本的 Tavotto 才有的功能，请升级后再打开"
        )


def validate_document(raw: Any, *, require_sources: bool = True) -> dict:
    """校验并原样返回文档载荷；不合法时抛 `DocumentError`。

    **只查骨架，不查每个字段。** 判据要挡住的是「这不是一份 Tavotto 文档」
    和「这个版本我读不了」；再往下逐字段较真会把**用户真实的编辑**挡在保存
    之外——那比存下一份有点怪的文档坏得多（共享规则 §2 的第一条优先级）。

    唯一的例外是非有限数，它由序列化那一步（`atomicio.dumps_json`）挡下：
    那不是"有点怪"，那是写出去谁都读不回来。

    schema 4 那一支由 `validate_chart_document` 校验（`require_sources` 原样转交）；
    schema 2 / 3 的判据与返回值不变。分派放在这里，保存、自动保存、槽位探测、
    恢复候选、版本节点、教程校验六个调用点一次覆盖，不另设端点或命名空间。
    """
    if not isinstance(raw, dict):
        raise DocumentError("invalid_document", "无效的排版（需要一个 JSON 对象）")

    _refuse_unsupported_requires(raw)

    schema = raw.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        if isinstance(schema, int) and schema > SCHEMA_CURRENT:
            raise DocumentError(
                "schema_too_new",
                f"这份排版来自更新的 Tavotto（schema {schema}），请升级后再打开",
            )
        raise DocumentError(
            "invalid_document",
            f"无效的排版（需要 schema {' 或 '.join(str(s) for s in SUPPORTED_SCHEMAS)}）",
        )

    if schema == SCHEMA_CHART_PROJECT:
        return validate_chart_document(raw, require_sources=require_sources)

    if schema == SCHEMA_PROJECT:
        canvases = raw.get("canvases")
        if not isinstance(canvases, list) or not canvases:
            raise DocumentError("invalid_document", "一份排版至少要有一张画布")

    return raw


def validate_chart_source(
    raw: Any, *, source_id: str | None = None, scene_digest: str | None = None
) -> dict:
    """校验不可变 INPUT SVG 引用；路径只由摘要派生，不接受客户端路径。

    ``bytesSha256`` 量的是整份输入字节，自包含包的 ``sceneDigest`` 量的是包内
    原场景。两者不互相替代；本判据也不授予 Figure 执行来源或实际重放资格。
    """
    from tavotto.rendercore.svgcheck import SVGBudget

    def invalid() -> None:
        raise DocumentError("chart_model_invalid", "无效的计算图表来源引用")

    if not isinstance(raw, dict) or set(raw) != CHART_SOURCE_KEYS:
        invalid()
    if type(raw["schema"]) is not int or raw["schema"] != CHART_SOURCE_SCHEMA:
        invalid()
    identity = raw["sourceId"]
    if not isinstance(identity, str) or not identity.strip() or "\x00" in identity:
        invalid()
    for key in ("bytesSha256", "sceneDigest"):
        if not isinstance(raw[key], str) or not _SHA256.fullmatch(raw[key]):
            invalid()
    size = raw["sizeBytes"]
    if type(size) is not int or not 0 < size <= SVGBudget().max_bytes:
        invalid()
    if (source_id is not None and identity != source_id) or (
        scene_digest is not None and raw["sceneDigest"] != scene_digest
    ):
        raise DocumentError("chart_source_mismatch", "计算图表来源引用与面板不一致")
    return dict(raw)


def validate_chart_document(raw: Any, *, require_sources: bool = True) -> dict:
    """校验 schema 4；由 ``validate_document`` 按 schema 号分派调用。

    捕获附件前可用 ``require_sources=False`` 校验待保存编辑；最终提交必须使用
    缺省值。这里只有格式与来源身份判据，不碰存储、不计算、不选择保存目录。
    """
    from . import chartmodel, svgstore

    # 图表包的检视 / 安装 / 写出直接调这里、不经 validate_document，所以这道守卫两处都要有
    _refuse_unsupported_requires(raw)
    if (
        not isinstance(raw, dict)
        or type(raw.get("schema")) is not int
        or raw["schema"] != SCHEMA_CHART_PROJECT
    ):
        raise DocumentError("invalid_document", "计算图表项目需要 schema 4")
    canvases = raw.get("canvases")
    if not isinstance(canvases, list) or not canvases:
        raise DocumentError("invalid_document", "一份排版至少要有一张画布")
    for canvas in canvases:
        if not isinstance(canvas, dict) or not isinstance(canvas.get("objects", []), list):
            raise DocumentError("invalid_document", "无效的画布对象列表")
        for obj in canvas.get("objects", []):
            if not isinstance(obj, dict):
                continue
            if "figureOrigin" in obj:
                try:
                    if obj.get("type") != "panel" or not isinstance(obj.get("fileId"), str):
                        raise ValueError("Figure origin requires a panel source")
                    svgstore.validate_origin(obj["figureOrigin"], source_id=obj["fileId"])
                except (ValueError, TypeError, RecursionError) as exc:
                    raise DocumentError("figure_snapshot_invalid", "无效的图表编辑来源") from exc
            if "chart" not in obj and "chartSource" not in obj:
                continue
            chart = obj.get("chart")
            if (
                obj.get("type") != "panel"
                or obj.get("fileKind") != "svg"
                or not isinstance(obj.get("fileId"), str)
                or not isinstance(chart, dict)
                or set(chart) != {"model", "binding"}
            ):
                raise DocumentError("chart_model_invalid", "无效的计算图表面板")
            try:
                model = chartmodel.validate_model(chart["model"])
                chartmodel.validate_binding(chart["binding"], model)
            except chartmodel.ChartModelError as exc:
                raise DocumentError(exc.code, exc.detail) from exc
            if "chartSource" not in obj and not require_sources:
                continue
            validate_chart_source(
                obj.get("chartSource"),
                source_id=obj["fileId"],
                scene_digest=model["scene_digest"],
            )
    return raw
