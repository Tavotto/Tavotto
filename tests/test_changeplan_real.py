# ruff: noqa: F811 - `env` 是从端点用例导入的 fixture，用例参数同名
"""修改方案的真 worker 冒烟（ADR 0206）：真脚本、真 manifest、真 warnings 形状，走完 B0 出图 → 固定提议（改一个字号）→ 候选 → 有效改动。

模型是注入的（永不真调）；worker 是直连的真子进程（写法与跳过条件同 `tests/test_specfix_real.py`）。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import changeplan as cp
from tests.test_changeplan_endpoints import (  # noqa: F401 - `env` 是 fixture
    env,
    post,
    post_assistant,
    wait,
)
from tests.test_specfix_real import SCRIPT, WORKER_PY, _rpc, _spawn_render

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="没有带科学栈的解释器，跳过真链路用例")


class RealAdapter:
    """把直连 worker 的协议命令包成端点用的 `override` / `preview_png_snapshot`。"""

    script_name = "fig.py"
    figures_dir = "/changeplan-real-figures"
    execution_replaces_current = False

    def __init__(self, proc):
        self.proc = proc

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        return _rpc(self.proc, {"cmd": "override", "stem": stem, "patches": patches})

    def preview_png_snapshot(self, stem, patches, width, **_kw):
        return _rpc(
            self.proc,
            {
                "cmd": "preview_png",
                "stem": stem,
                "patches": patches,
                "width": width,
                "with_manifest": True,
                "tag": "cp",
            },
        )


def test_real_worker_roundtrip_gives_one_effective_change_and_retires_the_worker(
    env, tmp_path, monkeypatch
):
    m, client, _figs, _fake, model, retired = env
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    proc, render = _spawn_render(real_dir, SCRIPT, "Kin")
    try:
        manifest = render([])["manifest"]
        title = next(e for e in manifest["elements"] if e.get("role") == "title")
        size = next(f for f in title["editable"] if f["prop"] == "fontsize")
        assert size["value"] == 9
        monkeypatch.setattr(
            m, "_resolve_engine_worker", lambda rel_id, **kw: (RealAdapter(proc), "Kin")
        )
        model.result = {
            "groups": [
                {
                    "comment_id": "c1",
                    "changes": [{"gid": title["gid"], "prop": "fontsize", "value": 14}],
                }
            ],
            "unhandled": [{"comment_id": "c2", "reason": "needs_script"}],
        }
        resp = post(client)
        assert resp.status_code == 202
        out = wait(client, resp.get_json()["plan_id"], timeout=120)
        assert out["state"] == "ready", out
        (group,) = out["plan"]["groups"]
        (change,) = group["changes"]
        assert (change["target_gid"], change["prop"], change["before"], change["after"]) == (
            title["gid"],
            "fontsize",
            9,
            14,
        )
        assert group["boxes"]["before"] and group["boxes"]["after"]
        assert all(len(b["box"]) == 4 for b in group["boxes"]["before"] + group["boxes"]["after"])
        assert out["replay_required"] is True and len(retired) == 1
        for name in ("before", "after"):
            assert client.get(out["plan"]["preview"][name]).data[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_real_worker_log_yscale_on_a_zero_based_axis_gets_a_positive_lower_limit(
    env, tmp_path, monkeypatch
):
    """真 manifest：动力学图的纵轴范围从 0 起，只改 `yscale` 会坍掉；方案要带上正数下限并问用户（维护者 2026-11-26）。"""
    m, client, _figs, _fake, model, _retired = env
    real_dir = tmp_path / "real_log"
    real_dir.mkdir()
    proc, render = _spawn_render(real_dir, SCRIPT, "Kin")
    try:
        manifest = render([])["manifest"]
        axes = next(e for e in manifest["elements"] if e.get("role") == "axes")
        lim = next(f for f in axes["editable"] if f["prop"] == "ylim")["value"]
        assert min(lim) <= 0 < max(lim)
        monkeypatch.setattr(
            m, "_resolve_engine_worker", lambda rel_id, **kw: (RealAdapter(proc), "Kin")
        )
        model.result = {
            "groups": [
                {
                    "comment_id": "c1",
                    "changes": [{"gid": axes["gid"], "prop": "yscale", "value": "log"}],
                }
            ],
            "unhandled": [],
        }
        resp = post(client)
        assert resp.status_code == 202
        out = wait(client, resp.get_json()["plan_id"], timeout=120)
        assert out["state"] == "ready", out
        (group,) = out["plan"]["groups"]
        assert group["confirm"]["kind"] == "log_lower_limit" and group["confirm"]["axis"] == "y"
        changes = {c["prop"]: c for c in group["changes"]}
        assert changes["yscale"]["after"] == "log"
        assert 0 < min(changes["ylim"]["after"]) < max(changes["ylim"]["after"])
        # 候选真的渲染出来：下限已经是正数，对数轴没有坍掉
        after = render(out["plan"]["candidate_patches"])["manifest"]
        ax_after = next(e for e in after["elements"] if e["gid"] == axes["gid"])
        got = {f["prop"]: f["value"] for f in ax_after["editable"]}
        assert got["yscale"] == "log" and min(got["ylim"]) > 0
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


#: 2×3 子图的图：每格 3 条曲线 + 图例 + 标题 / 轴标签，前两格带色条与两段文字；字号混着 5.6 / 6 / 7 / 8（真机 2026-12-15「所有的字体都改为 7pt」）
GRID_SCRIPT = r"""
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import numpy as np, matplotlib as mpl, matplotlib.pyplot as plt
OUT = Path(__file__).resolve().parent
def main():
    mpl.rcParams.update({'font.family':'serif','font.size':8,'axes.labelsize':8,'xtick.labelsize':7,'ytick.labelsize':7,'legend.fontsize':6.3})
    fig, axs = plt.subplots(2, 3, figsize=(7.16, 4.6), layout='constrained')
    x = np.linspace(0, 45, 60)
    for i, ax in enumerate(axs.flat):
        for k in range(3):
            ax.plot(x, np.sin(x/10+k)*(k+1)*100+300, label=f'series {k}', lw=0.9)
        ax.set_xlabel('Vehicle speed v (m/s)'); ax.set_ylabel('Thrust F_x (N)')
        ax.set_title(f'({"abcdef"[i]})', fontsize=8)
        ax.legend(fontsize=5.6, frameon=False)
        if i < 2:
            sc = ax.scatter(x[::5], x[::5]*10, c=x[::5], cmap='viridis', s=6)
            cb = fig.colorbar(sc, ax=ax); cb.set_label('g_2 (mm)', fontsize=7); cb.ax.tick_params(labelsize=6)
            ax.text(0.05, 0.9, 'peak 85 N m', transform=ax.transAxes, fontsize=5.6)
            ax.text(0.05, 0.3, 'prototype rating 35 N m', transform=ax.transAxes, fontsize=5.6)
    fig.savefig(OUT / 'fig.pdf')

if __name__ == '__main__':
    main()
"""


def _font_values(manifest) -> dict[str, float]:
    """改后 manifest 里所有**看得见**的、带字号的元素（含色条刻度）→ 字号。"""
    out = {}
    for e in manifest["elements"]:
        fields = {f["prop"]: f["value"] for f in e["editable"]}
        if fields.get("visible") is False:
            continue
        for prop in ("fontsize", "tick_fontsize"):
            if prop in fields:
                out[e["gid"]] = fields[prop]
    return out


def test_real_worker_bulk_sets_every_font_to_7_across_all_six_subplots(env, tmp_path, monkeypatch):
    """真 manifest：模型只给一条 `bulk`（所有字号 7），引擎在完整 manifest 上展开；改后真实渲染里每个可见文字都是 7。

    同时盯住元素表：六个子图都有元素进表（改前只有子图 (a)）；方案不带 `no_effect` / `over_limit`、覆盖率全达到（`coverage` 一行 reached == matched）。"""
    m, client, _figs, _fake, model, _retired = env
    real_dir = tmp_path / "real_bulk"
    real_dir.mkdir()
    proc, render = _spawn_render(real_dir, GRID_SCRIPT, "fig")
    try:
        manifest = render([])["manifest"]
        before = _font_values(manifest)
        assert len(before) >= 60 and set(before.values()) - {7.0}  # 字号确实混着，不是已经全 7
        monkeypatch.setattr(
            m, "_resolve_engine_worker", lambda rel_id, **kw: (RealAdapter(proc), "fig")
        )
        seen = {}
        real_call = model.__call__

        def spy(**kw):
            seen.update(kw)
            return real_call(**kw)

        monkeypatch.setattr(cp, "_CALL", spy)
        model.result = {
            "groups": [],
            "bulk": [
                {
                    "comment_id": "a1",
                    "select": {"roles": "all"},
                    "prop": "fontsize",
                    "value": 7,
                }
            ],
            "unhandled": [],
            "intent": "edit",
        }
        resp = post_assistant(client, patches=[], instruction="所有的字体都改为7pt大小")
        assert resp.status_code == 202, resp.get_json()
        out = wait(client, resp.get_json()["plan_id"], timeout=180)
        assert out["state"] == "ready", out
        plan = out["plan"]
        assert [u for u in plan["unhandled"] if u["comment_id"] == "a1"] == []
        (cov,) = plan["coverage"]
        assert (
            cov["prop"] == "fontsize"
            and cov["value"] == 7
            and cov["reached"] == cov["matched"] == len(before)
        )
        (group,) = plan["groups"]
        changed_gids = {c["target_gid"] for c in group["changes"]}
        after = render(plan["candidate_patches"])["manifest"]
        sizes = _font_values(after)
        assert set(sizes) == set(before)
        assert {v for v in sizes.values()} == {7.0}, {g: v for g, v in sizes.items() if v != 7.0}
        # 元素表：六个子图都有元素进表（表里没有的元素靠摘要数个数、靠 bulk 选中）
        user = seen["user"]
        table = json.loads(user.split("<elements>\n")[1].split("\n</elements>")[0])
        hosts = cp._axes_hosts(manifest)
        covered = {cp._axes_key(r["gid"], hosts) for r in table}
        assert {f"axes_{i}" for i in range(6)} <= covered, covered
        in_table = {r["gid"] for r in table}
        assert len(in_table & set(before)) < len(before)  # 确有表外的字号元素：bulk 不是多余的
        assert (
            changed_gids - in_table
        )  # 方案里有表外元素的改动：靠的是完整 manifest 展开，不是模型逐条列
        assert "<figure_summary>" in user
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


TWIN_SCRIPT = r"""
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import numpy as np, matplotlib.pyplot as plt
OUT = Path(__file__).resolve().parent
def main():
    fig, (a, b) = plt.subplots(1, 2, figsize=(7, 3), layout='constrained')
    x = np.linspace(0, 10, 20)
    a.plot(x, x); a.set_ylabel('Left A'); a.set_xlabel('x')
    t = a.twinx(); t.plot(x, x**2, color='r'); t.set_ylabel('Right A')
    sc = b.scatter(x, x, c=x); cb = fig.colorbar(sc, ax=b); cb.set_label('cb')
    b.set_ylabel('Left B')
    fig.savefig(OUT / 'fig.pdf')

if __name__ == '__main__':
    main()
"""


def test_real_worker_twinx_select_axes_keeps_own_elements_and_colorbar_host(tmp_path):
    """真 manifest 里 twinx 的 `follow_gids` 是双向（axes_0 ↔ axes_2）、色条单向（axes_1 → axes_3）：
    选 axes_0 时 axes_0 的轴标签一定在内（含孪生轴），选 axes_1 带上它的色条。（Codex P1）"""
    real_dir = tmp_path / "real_twin"
    real_dir.mkdir()
    proc, render = _spawn_render(real_dir, TWIN_SCRIPT, "fig")
    try:
        manifest = render([])["manifest"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    follows = {e["gid"]: e.get("follow_gids") for e in manifest["elements"] if e["role"] == "axes"}
    assert follows["axes_0"] == ["axes_2"] and follows["axes_2"] == ["axes_0"]  # 真实上游：双向
    assert follows["axes_1"] == ["axes_3"] and not follows.get("axes_3")  # 色条：单向

    def picked(axes):
        rule = cp.clean_bulk(
            [
                {
                    "comment_id": "a1",
                    "select": {"roles": ["axis_label"], "axes": axes},
                    "prop": "fontsize",
                    "value": 7,
                }
            ]
        )[0]
        return {e["gid"] for e, _p in cp.bulk_targets(manifest, rule)}

    assert {"axes_0.ylabel", "axes_2.ylabel"} <= picked(["axes_0"])
    assert "axes_1.ylabel" not in picked(["axes_0"])
    assert {"axes_1.ylabel", "axes_3.ylabel"} <= picked(["axes_1"])
