"""在科学栈解释器里跑：一个脚本 → 每张图的（引擎说的，图上画的）配对 JSON。

    python collect.py <输出目录> <脚本>[::入口] ...

引擎部分（manifest）与取证部分（truth）在同一进程、同一张画好的 Figure 上读。
"""

from __future__ import annotations

import contextlib
import json
import os
import runpy
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _stream in (sys.stdout, sys.stderr):  # Windows 默认代码页写不出中文
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")
# 引擎只写进用完即删的目录，不碰本机装着的那份 Tavotto 的数据
_SCRATCH = tempfile.TemporaryDirectory(prefix="display-audit-", ignore_cleanup_errors=True)
for _name, _sub in (("TAVOTTO_DATA_DIR", "data"), ("TAVOTTO_CONFIG_DIR", "cfg")):
    os.environ[_name] = str(Path(_SCRATCH.name) / _sub)
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "src" / "tavotto" / "engine")]

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import truth as T  # noqa: E402
from matplotlib.collections import Collection  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

import manifest as M  # noqa: E402  仅用于取「引擎说的」与 gid 身份
import overrides as O  # noqa: E402

COMPAT = HERE.parents[2] / "tests" / "compat"
#: CompatBench 脚本用的数据文件（它的 runner 也是拷到脚本旁边）
REPO_ASSETS = COMPAT / "assets"


def compat_case(src: Path) -> dict:
    """这个脚本在语料清单里的那一条；不是语料脚本 = 空。"""
    cases = json.loads((COMPAT / "manifest.json").read_text(encoding="utf-8"))["cases"]
    return next((c for c in cases if (COMPAT / c["script"]).resolve() == src), {})


def _drawn_tick_labels(axis) -> list:
    labels = [
        lab
        for tick in axis._update_ticks()
        for lab in (tick.label1, tick.label2)
        if lab.get_visible() and lab.get_text().strip()
    ]
    return labels


def truth_for(state, el: dict, fig) -> dict | None:
    gid, role = el["gid"], el["role"]
    obj = state.index.get(gid)
    if role == "ticks":
        host = state.index.get(gid.rsplit(".", 1)[0])
        axis = getattr(host, "xaxis" if gid.endswith("xticks") else "yaxis", None)
        if axis is None or not gid.endswith(("xticks", "yticks")):
            return None
        return T.merge([T.artist_facts(t) for t in _drawn_tick_labels(axis)])
    if role == "bar_series":
        kids = [state.index[g] for g in state.index if g.startswith(gid + ".bar_")]
        return T.merge([T.artist_facts(k) for k in kids])
    return T.artist_facts(obj) if obj is not None else None


def pixel_check(fig, artist, facts: dict) -> str | None:
    """反查取证本身：只留这一个图元画一遍，图上的不透明颜色必须都在事实列出的颜色里。

    返回 None = 没法判；"ok" / 说明文字。
    """
    alphas = facts.get("alpha")
    if artist.get_path_effects():
        return None  # 描边特效另画一层，事实里没有它
    if alphas != [1.0] or facts.get("mapped") or not artist.get_visible():
        return None
    claimed = []
    if facts["kind"] == "line":
        claimed += facts["color"] if facts["line"][0] else []
        claimed += facts.get("marker_face", []) + facts.get("marker_edge", [])
    else:
        claimed += facts["face"] + facts["edge"]
    want = {c for c in claimed if c != T.NONE}
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    canvas = FigureCanvasAgg(fig)
    renderer = canvas.get_renderer()
    renderer.clear()
    artist.draw(renderer)
    px = np.asarray(renderer.buffer_rgba()).reshape(-1, 4)
    solid = px[px[:, 3] == 255][:, :3]
    if not len(solid):
        return None  # 被裁掉 / 太细，没有实心像素
    cols, n = np.unique(solid, axis=0, return_counts=True)
    # 两色交界的混色像素不算：只看占比够大的颜色
    major = [c for c, k in zip(cols, n) if k >= max(12, 0.08 * n.sum())]
    ref = [np.array([int(w[i : i + 2], 16) for i in (1, 3, 5)]) for w in want]
    # Agg 落墨时截断、to_hex 四舍五入：同一个颜色两边会差 1 级

    def explained(c) -> bool:
        c = c.astype(float)
        if any(abs(r - c).max() <= 1 for r in ref):
            return True
        for a in ref:  # 面与边交界处的抗锯齿：落在两个已知颜色的连线上
            for b in ref:
                d = (b - a).astype(float)
                if d.any():
                    t = float(np.clip((c - a) @ d / (d @ d), 0, 1))
                    if abs(a + t * d - c).max() <= 2:
                        return True
        return False

    extra = {"#%02x%02x%02x" % tuple(c) for c in major if not explained(c)}
    return f"像素里有事实没列的颜色 {sorted(extra)}，事实 {sorted(want)}" if extra else "ok"


def collect_figure(fig, stem: str) -> dict:
    fig.canvas.draw()
    state = O.FigState(fig)
    M.instrument(state)
    man = M.build_manifest(state, stem)
    fig.canvas.draw()
    rows, pixels = {}, {"ok": 0, "unjudged": 0, "bad": []}
    for el in man["elements"]:
        try:
            facts = truth_for(state, el, fig)
        except Exception as e:
            rows[el["gid"]] = {"error": f"{type(e).__name__}: {e}"}
            continue
        if facts is None:
            continue
        rows[el["gid"]] = facts
        obj = state.index.get(el["gid"])
        if isinstance(obj, (Line2D, Collection, Patch)):
            verdict = pixel_check(fig, obj, facts)
            if verdict == "ok":
                pixels["ok"] += 1
            elif verdict is None:
                pixels["unjudged"] += 1
            else:
                pixels["bad"].append([el["gid"], verdict])
    handles = {}
    for el in man["elements"]:
        if el["role"] != "legend_text":
            continue
        text = state.index.get(el["gid"])
        for leg in [a.get_legend() for a in fig.axes] + list(fig.legends):
            if leg is not None and text in leg.get_texts():
                arts = T.legend_handle_artists(leg, text)
                handles[el["gid"]] = [T.artist_facts(a) for a in arts]
    return {"stem": stem, "manifest": man, "truth": rows, "handles": handles, "pixels": pixels}


def run_script(spec: str, out: Path) -> None:
    path, _, entry = spec.partition("::")
    src = Path(path).resolve()
    name = src.stem
    figs: list = []
    keep = plt.close
    plt.close = lambda *a, **k: None  # 脚本 close 掉的图也要看
    show, plt.show = plt.show, lambda *a, **k: None
    cwd = os.getcwd()
    result: dict = {"script": spec, "figures": []}
    case = compat_case(src)
    ran = False  # 脚本自己跑完了没有：之后抛的错都是本工具 / 引擎的
    try:
        with tempfile.TemporaryDirectory() as tmp, matplotlib.rc_context():
            near = [
                *src.parent.iterdir(),
                *(
                    REPO_ASSETS.iterdir()
                    if REPO_ASSETS in src.parents or "compat" in src.parts
                    else ()
                ),
            ]
            for f in near:  # 旁边的数据文件跟过去，产物不落回仓库
                if f.is_file() and f.suffix != ".pyc":
                    (Path(tmp) / f.name).write_bytes(f.read_bytes())
            for dest, extra in (case.get("extra_files") or {}).items():
                (Path(tmp) / dest).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / dest).write_bytes((COMPAT / extra).read_bytes())
            os.chdir(tmp)
            sys.argv = [src.name]  # 脚本只该看到自己的名字
            sys.path.insert(0, tmp)
            with contextlib.redirect_stdout(sys.stderr):
                ns = runpy.run_path(
                    src.name, run_name="__main__" if entry in ("", "__main__") else "audit"
                )
                if entry not in ("", "__main__"):
                    ns[entry]()
            sys.path.remove(tmp)
            ran = True
            figs = [plt.figure(n) for n in plt.get_fignums()]
            for i, fig in enumerate(figs):
                result["figures"].append(collect_figure(fig, f"{name}-{i}"))
    except BaseException as e:  # 语料里有故意失败的脚本：如实记，不算干净
        result["error"] = f"{type(e).__name__}: {e}"
        # 只有清单声明依赖环境的脚本（如 usetex 要系统 TeX）自己跑挂才算意料之中
        result["expected_error"] = (
            not ran and case.get("classification") == "environment_dependency"
        )
        result["trace"] = traceback.format_exc()[-1500:]
    finally:
        os.chdir(cwd)
        plt.close, plt.show = keep, show
        plt.close("all")
        matplotlib.rcdefaults()
    (out / f"{name}.json").write_text(
        json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8"
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    out = out.resolve()
    for s in list(sys.argv[2:]):
        run_script(s, out)
