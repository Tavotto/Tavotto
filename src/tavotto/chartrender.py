"""声明式图表的脚手架、组合与引擎身份：不依赖应用入口，项目目录由调用方给出。

``app`` 里的同名私有函数是它的薄包装（补当前项目目录）；统一图表文档直接用这里。
"""

from __future__ import annotations

import base64

SPAWN_TIMEOUT_S = 90


def scaffold(
    root,
    model: dict,
    frame: dict,
    *,
    render_profile: str | None = None,
    patches: list | None = None,
    legend: list | None = None,
    outline_text: bool = False,
    include_series_points: bool = True,
    check_font_faces: bool = False,
    archive_order=None,
    simplify_paths: bool = False,
    former_looks=(),
) -> dict:
    """用项目 worker 解释器跑一次脚手架子进程（无脚本、无会话、用完即弃）。

    解释器解析走 `pool.resolve_worker_python` 的既有优先级（项目环境决定论）；
    matplotlib 缺失/坏环境时错误以稳定码上抛，不静默换内置 runtime。
    ``legend``（N4）：绑定合同的 legend 块，非空时透传给 worker——worker 端
    用同一个 validate_legend_spec 再核一遍，不信任父进程。
    """
    from . import chartjob
    from .engine import chartprocess, pool

    chartjob.checkpoint()
    req = {"model": model, "frame": frame, "salt": "tavotto"}
    if archive_order is not None:
        req["archive_order"] = archive_order
    if simplify_paths:
        req["simplify_paths"] = True
    if former_looks:
        req["former_looks"] = list(former_looks)
    if render_profile is not None:
        req.update(render_profile=render_profile, patches=patches or [])
    if not include_series_points:
        req["include_series_points"] = False
    if check_font_faces:
        req["check_font_faces"] = True
    if legend:
        req["legend"] = legend
    if outline_text:
        req["outline_text"] = True
    payload = chartprocess.run_request(root, req, timeout=SPAWN_TIMEOUT_S)
    if not payload.get("ok"):
        raise pool.WorkerError(
            payload.get("error", ""), code=payload.get("code") or "svg_scaffold_invalid"
        )
    result = {
        "fragment": base64.b64decode(payload["fragment_b64"]),
        "facts": payload.get("facts", {}),
        "engine": payload.get("engine", {}),
    }
    for key in (
        "manifest",
        "roles",
        "gid_roles",
        "coordinates",
        "svg_members",
        "archive_orders",
        "archive_looks",
        "paint_order_overrides",
        "warnings",
        "unrestored",
    ):
        if key in payload:
            result[key] = payload[key]
    return result


def source_frame(source, scene, root=None):
    from .rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

    if root is None:
        root = parse_svg(strip_matplotlib_doctype(source))
    view_box = scene["view_box"] or [0.0, 0.0, scene["w_pt"] * 96 / 72, scene["h_pt"] * 96 / 72]
    return {
        "view_box": view_box,
        "w_pt": scene["w_pt"],
        "h_pt": scene["h_pt"],
        "preserve": root.get("preserveAspectRatio"),
    }


def compose_declared(
    source,
    model,
    binding,
    frame,
    requested_profile,
    requested_edits,
    *,
    outline_text=False,
    archive=None,
    include_series_points=False,
    simplify_paths=False,
    former_looks=(),
    scaffold,
):
    """Render every declarative source using the same worker, ownership and engine checks."""
    from . import chartbundle, svgcompose
    from .engine import chartprofile, exportreq

    def check_engine(result):
        actual = result.get("engine") or {}
        for key in ("matplotlib", "numpy"):
            if model["engine"].get(key) and actual.get(key) != model["engine"][key]:
                raise exportreq.ExportRequestError(
                    "chart_engine_mismatch", f"engine {key} does not match the model", {}
                )

    if requested_profile == chartprofile.LEGACY_PROFILE:
        if binding.get("legend"):
            # legacy 组合器没有真图例能力（不创建 Legend、不放置 legend
            # role）：带着 legend 合同静默忽略它 = 图例凭空消失的半接，
            # 不许发生。native 组合的半接由下面的 composed 闸兜住。
            raise exportreq.ExportRequestError(
                "chart_render_unsupported",
                "the legacy render profile cannot honor a legend binding",
                {},
            )
        # 保留既有两参调用及历史renderer：v1可见图摘要依赖其精确输出。
        result = scaffold(model, frame)
        check_engine(result)
        svg = svgcompose.compose_scene(
            source, binding, result["fragment"], model, origin=tuple(frame["view_box"][:2])
        )
        if archive is not None:
            chartbundle.verify_replay(archive, svg)
        return svg, result

    def compose(result, *, key_order=False):
        combined = svgcompose.compose_native_scene(
            source, binding, result, model, outline_text=outline_text, key_order=key_order
        )
        composition = combined.get("composition") or {}
        if (
            composition.get("composed") is not True
            or not isinstance(combined.get("manifest"), dict)
            or result.get("warnings")
            or result.get("unrestored")
            or combined.get("warnings")
            or combined.get("unrestored")
        ):
            raise exportreq.ExportRequestError(
                "chart_render_unsupported",
                "chart scene has no verified final editable representation",
                {},
            )
        return combined

    def draw(order=None, simplify=simplify_paths, looks=former_looks):
        result = scaffold(
            model,
            frame,
            render_profile=requested_profile,
            patches=requested_edits,
            outline_text=outline_text,
            include_series_points=include_series_points,
            **({"archive_order": order} if order else {}),
            **({"simplify_paths": True} if simplify else {}),
            **({"former_looks": looks} if looks else {}),
            # N4：legend 合同随 binding 走——脚手架据此创建真图例。
            **({"legend": binding["legend"]} if binding.get("legend") else {}),
        )
        check_engine(result)
        return result

    def verified(result):
        scene = compose(result)
        if archive is not None:
            try:
                chartbundle.verify_replay(archive, scene["svg"])
            except chartbundle.ChartBundleError as exc:
                if exc.code != "chart_source_mismatch" or not scene["alternate_hidden_order"]:
                    raise
                # Older desktop SVGs appended hidden groups in key order. Recompose the
                # same worker output and require the full archived digest in that order.
                scene = compose(result, key_order=True)
                chartbundle.verify_replay(archive, scene["svg"])
        return scene["svg"], {
            **result,
            "manifest": scene["manifest"],
            "composition": scene["composition"],
        }

    # Archives drawn before path simplification was turned off, or by a renderer
    # that actually encountered 3.8 path effects or twins, may need that older
    # drawing again. So does one saved before a later drawing refinement
    # (chartlooks). Require a full replay for each candidate.
    result = draw()
    orders = [None, *result.pop("archive_orders", ())]
    looks = [former_looks, *result.pop("archive_looks", ())]
    candidates = [(order, simplify_paths, former_looks) for order in orders]
    if archive is not None:
        candidates += [(order, simplify_paths, former) for former in looks[1:] for order in orders]
        # Paths were still simplified before the first refinement.
        candidates += [(order, True, looks[-1]) for order in orders]
    for candidate in candidates:
        if candidate != candidates[0]:
            result = draw(*candidate)
            result.pop("archive_orders", None)
            result.pop("archive_looks", None)
        try:
            svg, verified_result = verified(result)
        except chartbundle.ChartBundleError as exc:
            if exc.code != "chart_source_mismatch" or candidate == candidates[-1]:
                raise
        else:
            _, simplify, former = candidate
            return svg, {**verified_result, "simplify_paths": simplify, "former_looks": former}


def engine_identity(root) -> dict:
    """worker 解释器里的计算环境身份（probe 子进程，零渲染）。"""
    from .engine import chartprocess, pool

    try:
        payload = chartprocess.run_request(root, {"probe": True}, timeout=SPAWN_TIMEOUT_S)
    except pool.WorkerError as exc:
        if exc.code == "svg_scaffold_invalid":
            raise pool.WorkerError(str(exc), code="chart_engine_unavailable") from exc
        raise
    if not payload.get("ok"):
        raise pool.WorkerError(
            payload.get("error", ""), code=payload.get("code") or "chart_engine_unavailable"
        )
    return payload["engine"]
