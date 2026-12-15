"""worker 协议 v1 的**信封语义**——两条执行入口共用的一份实现。

完整契约在 `docs/adr/0003-worker-protocol-v1.md`；本模块是它在 Python 侧的
唯一实现，`workerd/`（Rust supervisor）是另一侧的镜像。

## 为什么把它从 worker.py 拆出来

native bridge（ADR 0020）换掉的是**传输**（stdin/stdout → loopback socket）
和**执行方式**（Tavotto 挑解释器跑 → 用户自己的进程跑），**协议语义一个字节
都不换**：同一个请求信封、同一个响应信封、同一套 generation / render_revision
/ canonical_patch_hash 回显纪律、同一张错误码表。

抄一份进 bridge 就是造第二套协议语义——它一开始逐字相同，然后在某次「只给
bridge 加一个字段」之后分叉，而分叉的表现是 supervisor 的账本对不上号、
或者某个错误码只在一条入口上出现。所以信封收在这里，传输各写各的。

## 谁负责什么

* 本模块：信封解析 / 校验 / 分派 / 回显 / 错误信封；
* `figsession.LiveFigureSession`：Figure 到手之后的编辑语义；
* `worker.py` / `bridge_runner.py`：怎么把脚本跑起来 + 字节怎么进出。

纯标准库 + 兄弟模块 `patchspec`。
"""

from __future__ import annotations

import collections
import math
import sys
import traceback
from pathlib import Path

import figcapture
import patchspec

__all__ = [
    "PROTOCOL_VERSION",
    "V1_COMMANDS",
    "ProtocolError",
    "V1Handler",
    "echo",
    "hash_check",
    "int_arg",
    "v1_error",
]

#: 本实现的协议版本。升版规则见 ADR 0003：加字段不升版（两侧都必须容忍未知
#: 字段），改语义 / 删字段才升。
PROTOCOL_VERSION = 1

#: v1 命令集——不在表里的一律 unknown_cmd，绝不「猜一个最像的」。
V1_COMMANDS = frozenset(
    {
        "ping",
        "build",
        "render",
        "render_existing",
        "export_existing",
        "preview_png_existing",
        "render_png",
        "preview_png",
        "export",
        "cancel",
        "shutdown",
    }
)

#: 带 patches 的命令（要算 canonical hash 做序列化自检）
PATCH_COMMANDS = frozenset({"render", "preview_png", "export"})

#: 需要 stem 的命令
STEM_COMMANDS = frozenset({"render", "render_png", "preview_png", "export"})

#: 会在响应里带 `timings` 的命令（v1 **only**——legacy 信封的形状一字不改）。
#: 加字段不升协议版本（ADR 0003 §1：两侧都必须容忍未知字段）。
TIMED_COMMANDS = frozenset({"build", "render", "export"})


class ProtocolError(Exception):
    """v1 的结构化错误。`retryable` 是给 supervisor 看的：只有 internal
    （我们也不知道为什么）才值得重启后重试一次；bad_request / unknown_cmd /
    unknown_stem / script_error 重试多少次都是同一个结果。"""

    def __init__(
        self,
        code: str,
        message: str,
        retryable: bool = False,
        traceback_text: str = "",
        extra: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.traceback_text = traceback_text
        self.extra = extra or {}


def fatal_error_of(exc: BaseException) -> "ProtocolError | None":
    """异常自带协议码（`protocol_code`，目前只有 `preview_poisoned`）→ 不重试的 `ProtocolError`。

    这类错误意味着执行侧的磁盘产物对读方不可信：不能被归成 `internal`（会被 supervisor
    重启后重试）或 `script_error`，父进程要凭这个码判死会话。
    """
    code = getattr(exc, "protocol_code", None)
    if not isinstance(code, str) or not code:
        return None
    return ProtocolError(
        code,
        str(exc) or exc.__class__.__name__,
        retryable=False,
        traceback_text=traceback.format_exc(),
    )


def int_arg(payload: dict, key: str, default: int) -> int:
    """payload 里的整数参数（width / dpi）；写错类型报 bad_request。"""
    raw = payload.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ProtocolError("bad_request", f"payload.{key} 必须是整数")
    try:
        return int(raw)
    except ValueError as exc:
        raise ProtocolError("bad_request", f"payload.{key} 必须是整数: {raw!r}") from exc


def echo(req: dict) -> dict:
    """v1 响应里原样回显的信封字段。

    generation / revision / hash **执行侧一律不解释**：它们是 supervisor 的
    账本（哪一代 worker、渲染到第几版、这组 patch 的身份），执行侧插手只会
    多出一个可能与账本不一致的地方。回显让上层能把响应对回请求。
    """
    out = {"protocol_version": PROTOCOL_VERSION, "request_id": req.get("request_id")}
    for key in ("worker_generation", "render_revision", "canonical_patch_hash"):
        if key in req:
            out[key] = req[key]
    return out


def hash_check(req: dict) -> dict:
    """自己也算一遍 canonical hash，与请求里带的对不上就标记出来。

    **不拒绝执行**：分歧只可能来自「另一种语言的序列化实现」（Rust
    supervisor），当场拒绝会把一个可观测的对齐问题变成一次用户可见的渲染
    失败。标记 + stderr 警告，让上层发现并去修序列化。
    """
    claimed = req.get("canonical_patch_hash")
    if not isinstance(claimed, str) or not claimed:
        return {}
    payload = req.get("payload")
    patches = payload.get("patches", []) if isinstance(payload, dict) else []
    mine = patchspec.patch_hash(patches)
    if mine == claimed:
        return {}
    print(
        f"[protocol] canonical_patch_hash 不一致: 请求 {claimed} / "
        f"本地 {mine}（照常执行，请检查两侧的规范化实现）",
        file=sys.stderr,
    )
    return {"hash_mismatch": True, "worker_patch_hash": mine}


def v1_error(req: dict, exc: ProtocolError) -> dict:
    err = {
        "code": exc.code,
        "retryable": exc.retryable,
        "message": exc.message,
        "traceback": exc.traceback_text,
    }
    err.update(exc.extra)
    return {"ok": False, **echo(req), "error": err}


class V1Handler:
    """v1 信封 → v1 响应。**两条入口共用的分派逻辑。**

    子类只需回答两个执行侧才知道的问题：

    * `ensure_built(timings)` —— 「脚本跑了吗」。safe worker 在这里第一次跑
      用户脚本；native bridge 的脚本早就在用户自己的进程里跑过了，是空操作。
    * `build_result(timings)` —— build 响应的 body（stems + descriptors）。

    需要额外命令的入口重写 `commands()` 与 `handle_extra()`（native bridge
    的 `continue` 走这条），**绝不新造一套信封**。
    """

    def __init__(self, session):
        self.session = session
        # 见过的 request_id（v1 的 cancel 用来分辨「那条已经跑完了」和
        # 「根本没见过这个 id」）。执行侧串行读请求，能读到 cancel 就说明
        # 目标请求早已结束——只留最近一小段，不做无上限的账本。
        self._seen: collections.deque = collections.deque(maxlen=64)

    # ---------------- 子类接口 ----------------
    def commands(self) -> frozenset:
        return V1_COMMANDS

    def unbuilt_commands(self) -> frozenset:
        """Fixed task commands that have no user-code build phase."""
        return frozenset()

    def ensure_built(self, timings: dict | None = None) -> None:
        return None

    def configure_run(self, payload: dict) -> None:
        """Safe workers receive exact argv privately before any user code runs."""
        return None

    def build_result(self, timings: dict) -> dict:
        raise NotImplementedError

    def require_existing_execution(self, expected) -> None:
        """Only an entry with an actual execution fact may grant this request."""
        raise ProtocolError(
            "svg_source_unavailable", "This entry cannot prove the existing execution."
        )

    def require_existing_figure(self, stem) -> None:
        if not getattr(self, "built", False) or stem not in self.session.states:
            raise ProtocolError(
                "svg_source_unavailable", "The existing Figure is no longer available."
            )

    def select_artifact(self, context) -> None:
        if context is not None:
            raise ProtocolError(
                "artifact_source_unavailable",
                "This execution mode cannot select a disk artifact.",
                extra={"reason": "unsupported_render_state"},
            )

    def handle_extra(self, cmd: str, req: dict, payload: dict) -> dict:
        raise ProtocolError("unknown_cmd", f"未知指令: {cmd}")

    # ---------------- 分派 ----------------
    def handle_v1(self, req: dict) -> dict:
        """v1 信封 → v1 响应。抛 `ProtocolError` 由 `v1_error()` 转成错误信封。

        **名字不叫 `handle`**：safe worker 还带着一套 legacy 扁平信封，它的
        入口历来就叫 `handle`。两者同名的话子类的 legacy 方法会静默顶掉本
        方法，表现是每条 v1 请求都被 legacy 分支答成「未知指令」——第一次
        重构时就是这样红的。
        """
        rid = req.get("request_id")
        if req.get("protocol_version") != PROTOCOL_VERSION:
            raise ProtocolError(
                "bad_request",
                f"不支持的 protocol_version: {req.get('protocol_version')!r}"
                f"（本实现说 v{PROTOCOL_VERSION}）",
            )
        if not isinstance(rid, str) or not rid:
            raise ProtocolError("bad_request", "request_id 必须是非空字符串")
        cmd = req.get("cmd")
        if not isinstance(cmd, str) or not cmd:
            raise ProtocolError("bad_request", "cmd 必须是非空字符串")
        payload = req.get("payload", {})
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ProtocolError("bad_request", "payload 必须是对象")
        for key in ("worker_generation", "render_revision"):
            val = req.get(key)
            if val is not None and not isinstance(val, int):
                raise ProtocolError("bad_request", f"{key} 必须是整数")
        known = self.commands()
        if cmd not in known:
            raise ProtocolError("unknown_cmd", f"未知指令: {cmd}", extra={"known": sorted(known)})

        self._seen.append(rid)

        if cmd == "shutdown":
            raise SystemExit(0)
        if cmd == "ping":
            return {}
        if cmd == "cancel":
            return self.cancel(payload)

        if cmd in self.unbuilt_commands():
            return self.handle_extra(cmd, req, payload)

        existing_command = {
            "render_existing": "render",
            "export_existing": "export",
            "preview_png_existing": "preview_png",
        }.get(cmd)
        existing = existing_command is not None
        if existing:
            self.require_existing_execution(payload.get("expected_execution_id"))
            self.require_existing_figure(req.get("stem"))
            # Reuse the same renderer, patch validation, timings and response shape.
            cmd = existing_command

        patches = payload.get("patches", [])
        if cmd in PATCH_COMMANDS and not isinstance(patches, list):
            raise ProtocolError("bad_request", "payload.patches 必须是数组")
        require_built = payload.get("require_built", False) if cmd == "export" else False
        snapshot_only = payload.get("snapshot_only", False) if cmd == "export" else False
        if not isinstance(require_built, bool) or not isinstance(snapshot_only, bool):
            raise ProtocolError("bad_request", "require_built 与 snapshot_only 必须是布尔值")
        require_built = existing or require_built
        saved_background_from = payload.get("saved_background_from") if cmd == "export" else None
        # Reject malformed requests before ensure_built() can run a script.
        # Only the source format crosses the wire, never arbitrary savefig arguments.
        if saved_background_from is not None and (
            not require_built
            or patches
            or payload.get("transparent")
            or (payload.get("svg_path") is not None and not snapshot_only)
            or saved_background_from not in ("png", "jpg", "jpeg", "tif", "tiff", "pdf")
            or str(payload.get("format", "pdf")).lower() not in ("png", "jpeg", "pdf", "eps")
        ):
            raise ProtocolError(
                "bad_request", "saved_background_from requires the unedited source Figure"
            )

        # 阶段计时（毫秒）。**只在 v1 出现**，legacy 信封的形状一字不改。
        timings: dict[str, float] = {}
        #: 这一版的预览表示法（ADR 0022）。与 `timings` 同一条纪律：**只在 v1
        #: 出现**，出参形态传下去，legacy 的 `{ok, manifest, warnings}` 一字不动。
        preview: dict = {}
        self.configure_run(payload)
        if cmd == "build":
            getattr(self, "configure_selftest_probe", lambda _payload: None)(payload)
        self.select_artifact(payload.get("artifact_source"))
        context = getattr(self.session, "artifact_source", None)
        if context is not None and cmd in PATCH_COMMANDS:
            try:
                figcapture.artifact_request(
                    context["render_policy"],
                    {k: context[k] for k in ("bytes_sha256", "size_bytes")},
                    patches,
                )
            except figcapture.ArtifactContextError as exc:
                raise ProtocolError(exc.code, str(exc), extra={"reason": exc.reason}) from exc
        if require_built or snapshot_only:
            if not getattr(self, "built", True) or req.get("stem") not in self.session.states:
                raise ProtocolError(
                    "svg_source_unavailable",
                    "An already built Figure session is required for SVG capture.",
                )
        else:
            try:
                self.ensure_built(timings)
            except ProtocolError as exc:
                # 脚本失败时它从项目外加载过的本地模块也带回去（诊断包「脚本源码」用；已有的键不覆盖）
                for key, value in getattr(self, "external_module_facts", lambda: {})().items():
                    exc.extra.setdefault(key, value)
                # 自检探针（ADR 0221 §五）：失败的回复也带账本的位置类别；没开探针就是空表
                for key, value in getattr(self, "selftest_probe_facts", lambda: {})().items():
                    exc.extra.setdefault(key, value)
                raise
        if cmd == "build":
            return {**self.build_result(timings), "timings": timings}
        if cmd not in V1_COMMANDS:
            return self.handle_extra(cmd, req, payload)

        result: dict = {}
        stem = req.get("stem")
        fig = self.session
        if cmd in STEM_COMMANDS:
            if not isinstance(stem, str) or not stem:
                raise ProtocolError("bad_request", "stem 必须是非空字符串")
            failure = fig.failures.get(stem)
            if stem not in fig.states and failure is not None:
                # 这张图被逐图隔离了：说原因，不要说"stem 不存在"（Codex #978）
                raise ProtocolError(
                    failure["code"],
                    f"stem {stem} 的预览没能捕获: {failure['message']}",
                    extra={"known": sorted(fig.states), "failed": True},
                )
            if stem not in fig.states:
                raise ProtocolError(
                    "unknown_stem",
                    f"stem 不存在: {stem}",
                    # 沙盒里落空的探路调用（#1254）：「没出图」的错误带上，父进程判脚本目录里找不找得到
                    extra={
                        "known": sorted(fig.states),
                        **getattr(self, "probe_miss_facts", lambda: {})(),
                    },
                )

        # 参数校验全部先做完再进渲染：混在下面那个 try 里的话，matplotlib 自己
        # 抛的 ValueError（画的时候什么都可能抛）会被当成「调用方参数写错了」，
        # 报出 retryable=false 的 bad_request——排障时指向完全错误的方向。
        if cmd == "export":
            path = payload.get("path")
            if not isinstance(path, str) or not path:
                raise ProtocolError("bad_request", "payload.path 必须是非空字符串")
            svg_path = payload.get("svg_path")
            svg_fonttype = svg_text_path = None
            transparent = None
            if snapshot_only and svg_path is None:
                raise ProtocolError("bad_request", "snapshot_only 需要 SVG companion 路径")
            if svg_path is not None:
                if not isinstance(svg_path, str) or not svg_path:
                    raise ProtocolError("bad_request", "payload.svg_path 必须是非空字符串")
                if str(payload.get("format", "pdf")).lower() != "pdf":
                    raise ProtocolError("bad_request", "payload.svg_path 只支持 PDF 导出")
                if Path(svg_path).resolve() == Path(path).resolve():
                    raise ProtocolError("bad_request", "PDF 与 SVG 导出路径必须不同")
            # 加字段协议（ADR 0144）：旧 worker 不认这两个键、静默忽略，应答里就没有 `svg_text` /
            # 不是文字写法——调用方据此（与文件里有没有 <text>）如实回退为轮廓。
            svg_fonttype = payload.get("svg_fonttype")
            if svg_fonttype is not None and svg_fonttype not in ("path", "none"):
                raise ProtocolError("bad_request", "payload.svg_fonttype 只能是 path 或 none")
            if svg_fonttype == "none" and str(payload.get("format", "pdf")).lower() != "svg":
                raise ProtocolError("bad_request", "payload.svg_fonttype 只用于 SVG 导出")
            # 加字段协议（QA 1207 P1-5）：位图用的透明中间 PDF——figure / axes 底色一并去掉（`savefig(transparent=True)`）。
            # 只认严格布尔、只给 PDF 序列化；不与配对 SVG 同用（SVG 照旧不透明）。旧 worker 静默忽略、应答里没有 `transparent`。
            transparent = payload.get("transparent")
            if transparent is not None:
                if not isinstance(transparent, bool):
                    raise ProtocolError("bad_request", "payload.transparent 必须是布尔值")
                if transparent and str(payload.get("format", "pdf")).lower() != "pdf":
                    raise ProtocolError("bad_request", "payload.transparent 只用于 PDF 导出")
                if transparent and svg_path is not None:
                    raise ProtocolError("bad_request", "payload.transparent 不与 svg_path 同用")
            svg_text_path = payload.get("svg_text_path")
            if svg_text_path is not None:
                if not isinstance(svg_text_path, str) or not svg_text_path or svg_path is None:
                    raise ProtocolError(
                        "bad_request", "payload.svg_text_path 必须是非空字符串，且要带 svg_path"
                    )
                if snapshot_only:
                    raise ProtocolError("bad_request", "snapshot_only 不写保留文字的变体")
                if len({Path(p).resolve() for p in (svg_text_path, svg_path, path)}) != 3:
                    raise ProtocolError("bad_request", "PDF、SVG 与保留文字 SVG 的路径必须互不相同")
        width = int_arg(payload, "width", 800 if cmd == "render_png" else 400)
        dpi = int_arg(payload, "dpi", 600)
        # 可选：这一次预览 SVG 用的 dpi（缺省 = 会话的 preview_dpi）。
        # 非正数一律 bad_request——0 会让 matplotlib 抛在渲染里，报出来的
        # 是 internal + 一段 traceback，指向完全错误的方向。
        preview_dpi = None
        if "preview_dpi" in payload and payload["preview_dpi"] is not None:
            preview_dpi = int_arg(payload, "preview_dpi", fig.preview_dpi)
            if preview_dpi <= 0:
                raise ProtocolError("bad_request", f"payload.preview_dpi 必须为正: {preview_dpi}")
        # 可选：把这次的预览 SVG 一并放进响应（与 manifest 原子配对）。
        # 只认真正的布尔值——"false"/0 这类写法在真值判断下会静默地做反，
        # 而这个字段决定的是「调用方能不能拿到配对的 SVG」，静默出错代价太大。
        inline_svg = payload.get("inline_svg", False)
        if not isinstance(inline_svg, bool):
            raise ProtocolError("bad_request", f"payload.inline_svg 必须是布尔值: {inline_svg!r}")
        with_manifest = payload.get("with_manifest", False)
        if not isinstance(with_manifest, bool):
            raise ProtocolError("bad_request", "payload.with_manifest 必须是布尔值")
        # 可选（ADR 0208 §二，加字段不升版）：export 顺带把数据点换算成这次导出绘制里的位置。
        # 旧 worker 不认识这个字段、回包里就没有 `data_points`——调用方据此判「换算不了」，不在外面重算。
        data_points = payload.get("data_points") if cmd == "export" else None
        if data_points is not None:
            data_points = _data_point_requests(data_points, snapshot_only)
            if payload.get("svg_path") is not None or payload.get("svg_text_path") is not None:
                # 配对 SVG 的单次绘制（teedraw）与测量钩子叠在一起没验证过：不放行，不猜
                raise ProtocolError(
                    "bad_request", "payload.data_points 不与 svg_path / svg_text_path 同用"
                )

        try:
            if cmd == "render":
                result = fig.do_render(stem, patches, timings, preview_dpi, inline_svg, preview)
            elif cmd == "render_png":
                result = fig.do_render_png(stem, width)
            elif cmd == "preview_png":
                result = fig.do_preview_png(
                    stem,
                    patches,
                    width,
                    str(payload.get("tag", "p")),
                    **({"with_manifest": True} if with_manifest else {}),
                )
            elif cmd == "export":
                result = fig.do_export(
                    stem,
                    patches,
                    payload["path"],
                    str(payload.get("format", "pdf")),
                    dpi,
                    timings,
                    **({"svg_path": svg_path} if svg_path is not None else {}),
                    **({"snapshot_only": True} if snapshot_only else {}),
                    **({"svg_fonttype": svg_fonttype} if svg_fonttype is not None else {}),
                    **({"svg_text_path": svg_text_path} if svg_text_path is not None else {}),
                    **({"transparent": True} if transparent else {}),
                    **(
                        {"saved_background_from": saved_background_from}
                        if saved_background_from is not None
                        else {}
                    ),
                    **({"data_points": data_points} if data_points is not None else {}),
                )
        except ProtocolError:
            raise
        except figcapture.ArtifactContextError as exc:
            raise ProtocolError(exc.code, str(exc), extra=exc.params) from exc
        except figcapture.EpsBackgroundUnsupported as exc:
            raise ProtocolError(exc.code, str(exc)) from exc
        except figcapture.ExportRasterTooLarge as exc:
            # 调用方的请求太大，重试多少次都一样：不重试，也不是 internal
            raise ProtocolError(exc.code, str(exc), extra=exc.params) from exc
        except Exception as exc:  # noqa: BLE001
            fatal = fatal_error_of(exc)
            if fatal is not None:
                raise fatal from exc
            # 我们也不知道为什么——supervisor 重启后重试一次是合理的
            raise ProtocolError(
                "internal",
                str(exc) or exc.__class__.__name__,
                retryable=True,
                traceback_text=traceback.format_exc(),
            ) from exc
        if cmd in TIMED_COMMANDS:
            result["timings"] = timings
        if preview:
            result["preview"] = preview
        if cmd in PATCH_COMMANDS:
            # 这张图还欠着几条还原（`FigState.unrestored`，Codex #549 第八轮）。只在 v1
            # 上出现（与 `timings` / `preview` 同一条纪律，legacy 一字不动）：native 会话据此
            # 把图标成「与文档不一致」，判据只看这个数，不解析 warning。export / preview_png
            # 是临时套用一份列表再还原回会话列表，报的是**还原之后**的账（第九轮 P1）
            result["unrestored"] = len(fig.states[stem].unrestored)
        return result

    def cancel(self, payload: dict) -> dict:
        """**尽力而为的幂等 no-op**——这是协议里最容易被误解的一条。

        执行侧单线程串行读请求：正在跑 build/export 的时候根本读不到 cancel，
        等读到了那条请求早就结束了。所以这里不假装能中断 matplotlib，
        只回 ok + 一句诚实的 note。真正的硬取消 = supervisor kill 掉进程重启
        （`pool` 的超时路径就是这个语义）。
        """
        target = payload.get("request_id")
        if not isinstance(target, str) or not target:
            raise ProtocolError("bad_request", "cancel 需要 payload.request_id")
        seen = target in self._seen
        note = (
            "该请求已执行完毕，取消无事可做（执行侧串行执行，读到 cancel 时它必然已结束）"
            if seen
            else "没见过这个 request_id（可能已被淘汰出最近记录，或从未到达）"
        )
        return {"note": note, "cancelled": False, "seen": seen}


#: `export.data_points` 一次最多几个点（ADR 0208 §二；Agent 一次标注用不了这么多）。
MAX_DATA_POINTS = 256


def _data_point_requests(raw: object, snapshot_only: bool) -> list[dict]:
    """`payload.data_points` 的形状校验：`[{"axes": gid, "x": 数或串, "y": 数或串}]`，至多
    `MAX_DATA_POINTS` 个，不与 `snapshot_only` 同用。不合格一律 bad_request，不截断。"""
    if snapshot_only:
        raise ProtocolError("bad_request", "payload.data_points 不与 snapshot_only 同用")
    if not isinstance(raw, list) or len(raw) > MAX_DATA_POINTS:
        raise ProtocolError(
            "bad_request", f"payload.data_points 必须是至多 {MAX_DATA_POINTS} 项的数组"
        )
    out = []
    for item in raw:
        ok = (
            isinstance(item, dict)
            and set(item) == {"axes", "x", "y"}
            and isinstance(item["axes"], str)
            and item["axes"]
            and all(_coordinate_ok(item[k]) for k in ("x", "y"))
        )
        if not ok:
            raise ProtocolError("bad_request", "payload.data_points 的每一项要是 {axes, x, y}")
        out.append({"axes": item["axes"], "x": item["x"], "y": item["y"]})
    return out


def _coordinate_ok(v: object) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    return isinstance(v, str) and 0 < len(v) <= 200


def respond(handler: V1Handler, req: object, legacy=None) -> dict:
    """按信封分派。带 `protocol_version` 走 v1，否则交给 `legacy`（可选）。"""
    if not isinstance(req, dict):
        return v1_error({}, ProtocolError("bad_request", "请求必须是 JSON 对象"))
    if "protocol_version" not in req:
        if legacy is None:
            return v1_error(
                {}, ProtocolError("bad_request", "请求缺少 protocol_version（本入口只说 v1）")
            )
        return legacy(req)
    try:
        result = handler.handle_v1(req)
    except ProtocolError as exc:
        return v1_error(req, exc)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 — 兜底，绝不让执行侧静默退出
        return v1_error(
            req,
            ProtocolError(
                "internal",
                str(exc) or exc.__class__.__name__,
                retryable=True,
                traceback_text=traceback.format_exc(),
            ),
        )
    return {"ok": True, **echo(req), **hash_check(req), **result}
