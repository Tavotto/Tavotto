"""转换 / 改图校验运行的 runner（`ai_convert.run_validation` 注入的那个）：走现有 probe 路径，**用户同一解释器 / 同一路由**。

原先是 `app._convert_runner` 里的闭包；ADR 0248 第 3 期（`tavotto_convert`）要让宿主插件里的 MCP 进程用**同一份**，
所以搬进引擎（只改了「项目目录」的取法，其余逐字不变），`app._convert_runner` 现在只是它的一层薄壳。
纯标准库之外只依赖引擎里的纯模块；不 import Flask / app。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from . import ai_convert, execspec, figcapture, pool, probe, runconfig, shadowscript

LOG = logging.getLogger("tavotto")


def make_runner(
    project: Path,
    source_script: str,
    *,
    with_manifests: bool = False,
    entry: str | None = None,
    selection=None,
    snapshot: tuple[list, int, str] | None = None,
):
    """校验运行（注入 `ai_convert`）：走现有 probe 路径，**用户同一解释器 / 同一路由**；返回前退役它起的 worker。

    `selection` 同 `_ai_task_hooks`：给了就用它（runtime 面板当初那份运行配置），不给按项目默认配置。"""

    def current_run():
        if selection is not None:
            return selection()
        try:
            return runconfig.default_selection(project, source_script)
        except Exception:  # noqa: BLE001 —— 配置读不出来就按不带参数跑
            return None

    def runner(
        figures_dir: str,
        rel: str,
        write_roots: tuple[str, ...] | None = None,
        *,
        with_images: bool = False,
    ) -> dict:
        # `write_roots`：写入根绊线（ADR 0141 / 0143）——候选只许写候选目录（与 worker 基础设施目录），写项目文件在事件发生时失败
        roots_kw = {"write_roots": tuple(write_roots)} if write_roots else {}
        run = current_run()
        run_kw = {"run": run} if run is not None else {}
        # Validate the primary entry used by discovery/reopening. Generic probing
        # may try a helper after main fails; a helper's figure cannot certify the
        # complete converted script or hide its original execution error.
        entries = (
            [entry]
            if entry
            else probe.entry_candidates(
                figures_dir,
                rel,
                # 影子脚本（ADR 0143 修订）：候选字节在候选目录、项目里没有这个文件
                source=shadowscript.lookup(figures_dir, rel, execspec.write_roots_key(write_roots))
                if write_roots
                else None,
            )[:1]
        )
        result = probe.probe(figures_dir, rel, entries=entries, **run_kw, **roots_kw)
        try:
            if result.get("error"):
                err = result["error"]
                cause = (err.get("params") or {}).get("worker_code")
                module = (err.get("params") or {}).get("module")
                return {
                    "error": {
                        "code": err.get("code"),
                        "message": err.get("message"),
                        **({"cause": cause} if cause else {}),
                        # 缺依赖点名的模块（结构化字段）：转换的依赖决定据此并入计划，不解析文案
                        **({"module": module} if isinstance(module, str) and module else {}),
                        **(
                            {"write_violation": err["params"]["write_violation"]}
                            if isinstance((err.get("params") or {}).get("write_violation"), dict)
                            else {}
                        ),
                    }
                }
            stems = list(result.get("stems") or [])
            # An edit retains its source-owned outputs; a conversion owns new ones.
            owner = source_script if with_manifests else rel
            conflicts = probe._live_stem_conflicts(figures_dir, owner, stems)
            if conflicts:
                return {
                    "error": {
                        "code": probe.ERROR_STEM_CONFLICT,
                        "message": "Converted outputs still belong to another script; choose independent output names.",
                    }
                }
            descs = result.get("descriptors") or []
            size = descs[0].get("size_mm") if descs and isinstance(descs[0], dict) else None
            svg = None
            images = []
            worker = pool.peek(rel, figures_dir, **run_kw, **roots_kw) if stems else None
            if worker is not None:
                try:
                    p = Path(figcapture.usable_preview_path(worker.out_dir, stems[0], ".svg"))
                    if p.is_file() and p.stat().st_size <= ai_convert.PREVIEW_MAX_BYTES:
                        svg = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    svg = None
            if worker is not None and with_images:
                from .agent_runner import media

                total = 0
                for index, stem in enumerate(stems[: media.MAX_CHECK_IMAGES]):
                    try:
                        p = Path(worker.render_png(stem, 1000))
                        if (
                            not p.is_file()
                            or p.is_symlink()
                            or p.stat().st_size > media.MAX_IMAGE_BYTES
                        ):
                            continue
                        with p.open("rb") as handle:
                            raw = handle.read(media.MAX_IMAGE_BYTES + 1)
                        if total + len(raw) > media.MAX_CHECK_BYTES:
                            break
                        img = media.from_bytes(raw, f"Captured figure {index + 1}: {stem}")
                        if img is not None:
                            images.append(img.as_dict())
                            total += len(raw)
                    except Exception:  # noqa: BLE001 - failed live rendering cannot pass a visual check
                        return {
                            "error": {
                                "code": "preview_render_failed",
                                "message": f"Captured figure {index + 1} could not be rendered as an image.",
                            }
                        }
            out = {
                "stems": stems,
                "size_mm": size,
                "svg": svg,
                "images": images,
                "partial": result.get("partial", False),
                "failed_figures": result.get("failed_figures") or [],
                "dropped_figures": result.get("dropped_figures", 0),
                # Only the conversion runner consumes these project-relative
                # attempts; an older worker or absent ledger stays unknown.
                "redirected_write_attempts": getattr(
                    worker, "last_build_redirected_write_attempts", None
                ),
                "sandbox_files": getattr(worker, "last_build_sandbox_files", None),
                "inputs_read": getattr(worker, "last_build_inputs_read", None),
            }
            if with_manifests and worker is not None:
                out["source_sha256"] = getattr(worker, "last_build_source_sha256", None)
                mans = {}
                for stem in stems:
                    try:
                        mans[stem] = json.loads(
                            Path(
                                figcapture.usable_preview_path(worker.out_dir, stem, ".json")
                            ).read_text(encoding="utf-8")
                        )
                    except (OSError, ValueError):
                        continue
                out["manifests"] = mans
            if snapshot is not None and worker is not None and stems:
                # 修改方案（ADR 0206 PR 6）：在这个候选的 worker 上先套用户的 override（B0）再出图，与「改前」同口径同宽度；
                # 出不来就整条校验算失败（卡上不能缺「改后」的图）
                patches, width, want = snapshot
                try:
                    out["snapshot"] = worker.preview_png_snapshot(
                        want if want in stems else stems[0], patches, width
                    )
                except Exception:  # noqa: BLE001
                    return {
                        "error": {
                            "code": "preview_render_failed",
                            "message": "The candidate could not be rendered with the current overrides.",
                        }
                    }
            return out
        finally:
            try:
                pool.invalidate(
                    rel, figures_dir, run or None, only_run=True, force=True, **roots_kw
                )
            except Exception:  # noqa: BLE001 —— 退役失败不改变校验结论；池会按 LRU 淘汰
                LOG.warning("转换校验后的 worker 退役失败", exc_info=True)

    def force_cancel(
        figures_dir: str, rel: str, write_roots: tuple[str, ...] | None = None
    ) -> bool:
        """运行中取消：同键（同一份 run / write_roots）硬杀在跑的探测 worker，`runner` 里阻塞的 probe 随即读到 EOF 返回。"""
        run = current_run()
        run_kw = {"run": run} if run is not None else {}
        roots_kw = {"write_roots": tuple(write_roots)} if write_roots else {}
        return pool.force_cancel(rel, figures_dir, **run_kw, **roots_kw)

    runner.force_cancel = force_cancel  # type: ignore[attr-defined]
    runner.requires_source_identity = with_manifests  # type: ignore[attr-defined]

    def with_images(figures_dir, rel, write_roots):
        return runner(figures_dir, rel, write_roots, with_images=True)

    with_images.force_cancel = force_cancel
    runner.with_images = with_images

    def runtime_hint():
        # Planning evidence only: do not launch Python, adopt an environment or
        # confuse the CLI's ambient `python` with the project's validation worker.
        selected = pool.peek_worker_python(project)
        return (
            {"python": selected[0], "source": selected[1], "verified": False}
            if selected is not None
            else {"status": "not_selected", "verified": False}
        )

    runner.runtime_hint = runtime_hint
    return runner
