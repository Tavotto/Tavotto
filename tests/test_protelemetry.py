"""高级功能运行结果的匿名统计 `pro_feature_result`（CONSENT_VERSION 7）。

判据的主语：
* **词表**——对着源码：`QuickLayoutError` / `SubmissionCheckError` 的稳定码（含非字面量的两处）、路由自己回的码、引擎的 `metric` 字面量；
* **出口**——两条 `/api/pro/…/plan` 路由的**每一种结局**各发几条（成功、每个失败码、渲染失败、未捕获异常、没授权、被 4xx 拒绝）；
* **出站内容**——`telemetry._post` 收到的东西：异常文字里的金丝雀一个字节都不出去；
* **闸门**——没同意 / 旧版本 / 硬开关 / 引导舞台副本：零调用；记录自己出错：响应一字不变。
升版语义（旧同意不授权、重新同意不换 id）在 `tests/test_telemetry_v3_consent.py`，代理契约对拍在 `tests/test_telemetry_proxy.py`。
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from tavotto.engine import (
    onboardingstage,
    pool,
    protelemetry as pt,
    quicklayout,
    submissioncheck,
    telemetry,
)

ENGINE = Path(pt.__file__).parent
APP = ENGINE.parent / "app.py"
EVENT = "pro_feature_result"
CANARY = "ZZ_PATH_9K/Users/zz_alice_9k/secret_fig.pdf"
QL_URL = "/api/pro/quick-layout/plan"
SC_URL = "/api/pro/submission-check/plan"


# --------------------------------------------------------------------------- 词表对拍源码
def _text(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _consts(node) -> set[str]:
    return {
        c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str)
    }


def _engine_codes(source: str) -> set[str]:
    """`QuickLayoutError(...)` / `SubmissionCheckError(...)` 的首参：字面量直接取；变量名取函数里给它赋的所有字面量
    （含 `a if … else b`）；`result["error"]` 取同一份源码里 `….get("error") in (…)` 的元组。**认不出来就失败，不静默跳过。**"""
    tree = ast.parse(source)
    guarded: set[str] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Compare)
            and isinstance(n.left, ast.Call)
            and getattr(n.left.func, "attr", "") == "get"
            and n.left.args
            and _text(n.left.args[0]) == "error"
        ):
            for comp in n.comparators:
                guarded |= _consts(comp)
    out: set[str] = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assigned: dict[str, set[str]] = {}
        for n in ast.walk(fn):
            if (
                isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
            ):
                branches = (
                    [n.value.body, n.value.orelse] if isinstance(n.value, ast.IfExp) else [n.value]
                )
                assigned.setdefault(n.targets[0].id, set()).update(*(_consts(b) for b in branches))
        for n in ast.walk(fn):
            if not (
                isinstance(n, ast.Call)
                and getattr(n.func, "id", None) in ("QuickLayoutError", "SubmissionCheckError")
            ):
                continue
            arg = n.args[0]
            if _text(arg):
                out.add(_text(arg))
            elif isinstance(arg, ast.Name) and assigned.get(arg.id):
                out |= assigned[arg.id]
            elif isinstance(arg, ast.Subscript) and _text(arg.slice) == "error" and guarded:
                out |= guarded
            else:
                raise AssertionError(
                    f"认不出的错误码首参（{fn.name}:{n.lineno}）：{ast.dump(arg)[:80]}"
                )
    return {c for c in out if re.fullmatch(r"[a-z][a-z0-9_]*", c)}


def _route_codes() -> set[str]:
    """两条 plan 路由自己回的 `{"ok": False, "code": "<字面量>"}`。"""
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    out: set[str] = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name in (
            "api_pro_quick_layout_plan",
            "api_pro_submission_check_plan",
        ):
            for d in ast.walk(fn):
                if isinstance(d, ast.Dict):
                    kv = {_text(k): v for k, v in zip(d.keys, d.values, strict=True) if _text(k)}
                    ok = kv.get("ok")
                    if isinstance(ok, ast.Constant) and ok.value is False and _text(kv.get("code")):
                        out.add(_text(kv["code"]))
    return out


def _found_codes() -> set[str]:
    codes = _route_codes()
    for name in ("quicklayout.py", "submissioncheck.py"):
        codes |= _engine_codes((ENGINE / name).read_text(encoding="utf-8"))
    return codes


def test_reasons_equal_the_codes_the_source_can_raise():
    found = _found_codes()
    assert {
        "not_converged",
        "too_few",
        "render_failed",
        "journal_unknown",
        "figure_obstacle",
    } <= found, "扫描器要真的扫到东西（含非字面量的两处）"
    assert pt.NOT_A_RUN in found and pt.NOT_A_RUN not in pt.REASONS, "没授权不是一次运行"
    assert set(pt.REASONS) == (found - {pt.NOT_A_RUN}) | {"none", "other"}, (
        "加 / 删稳定码要同步 protelemetry.REASONS 与代理契约"
    )
    assert len(set(pt.REASONS)) == len(pt.REASONS)


def test_counter_proof_the_scan_goes_red_when_a_code_is_removed():
    shrunk = set(pt.REASONS) - {"too_few"}
    assert (_found_codes() - {pt.NOT_A_RUN} - shrunk) == {"too_few"}
    with pytest.raises(AssertionError, match="认不出"):
        _engine_codes("def f(x):\n    raise QuickLayoutError(x.code)\n")


def _metric_literals() -> set[str]:
    out: set[str] = set()
    for name in ("quicklayout.py", "quicklayoutfig.py"):
        tree = ast.parse((ENGINE / name).read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if _text(k) == "metric" and _text(v):
                        out.add(_text(v))
            elif (
                isinstance(n, ast.Call)
                and getattr(n.func, "id", None) == "spread"
                and len(n.args) > 1
            ):
                assert _text(n.args[1]), "spread() 的指标名必须是字面量"
                out.add(_text(n.args[1]))
            elif isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "metric" for t in n.targets
            ):
                out |= {c for c in _consts(n.value)}
    return out


def test_every_engine_metric_is_folded_or_listed_as_other():
    found = _metric_literals()
    assert {"edge", "gap", "overlap", "align_left", "scale", "obstacle", "label_offset"} <= found
    known = set(pt.METRIC_FOLD) | set(pt.METRIC_OTHER)
    assert found == known, (
        f"新指标要进 METRIC_FOLD 或 METRIC_OTHER：多 {sorted(found - known)}、少 {sorted(known - found)}"
    )
    assert set(pt.METRIC_FOLD.values()) == set(pt.METRIC_CLASSES)
    assert not set(pt.METRIC_OTHER) & set(pt.METRIC_FOLD)


def test_the_event_table_uses_exactly_these_vocabularies():
    spec = telemetry.EVENTS[EVENT]
    assert spec["feature"] == {"kind": "enum", "values": pt.FEATURES}
    assert spec["outcome"] == {"kind": "enum", "values": pt.OUTCOMES}
    assert spec["reason"] == {"kind": "enum", "values": pt.REASONS}
    assert spec["elapsed_bucket"] == {"kind": "enum", "values": pt.ELAPSED_BUCKETS}
    assert spec["figures"] == {"kind": "int", "max": pt.FIGURES_MAX}
    assert {k for k, v in spec.items() if v["kind"] == "bool"} == set(pt.UNMET_PROPS)
    assert set(spec) == {
        "feature",
        "outcome",
        "reason",
        "figures",
        "elapsed_bucket",
        *pt.UNMET_PROPS,
    }
    assert all(s["kind"] in ("enum", "int", "bool") for s in spec.values())
    assert "pro_feature_started" not in telemetry.EVENTS


# --------------------------------------------------------------------------- properties
def test_nested_row_failures_use_only_the_existing_alignment_flag():
    props = pt.properties(
        feature="quick_layout_figure",
        outcome="failed",
        reason="not_converged",
        error_text="not_converged: subrows",
    )
    assert telemetry.validate(EVENT, props) == props
    assert {k for k, v in props.items() if v is True} == {"unmet_align"}


def test_properties_pass_the_validator_and_fold_everything_unknown():
    props = pt.properties(
        feature="quick_layout_multi",
        outcome="failed",
        reason="not_converged",
        figures=6,
        seconds=7.0,
        error_text="not_converged: align_left,edge,gap,inset_edge,width",
    )
    assert telemetry.validate(EVENT, props) == props
    assert props["reason"] == "not_converged" and props["elapsed_bucket"] == "5_30s"
    assert {k for k, v in props.items() if v is True} == {
        "unmet_align",
        "unmet_edge",
        "unmet_gap",
        "unmet_other",
    }
    assert pt.properties(feature="x", outcome="done", reason="render_failed")["reason"] == "none"
    assert pt.properties(feature="x", outcome="failed", reason="")["reason"] == "other"


def test_canaries_never_reach_the_output():
    props = pt.properties(
        feature=CANARY,
        outcome=CANARY,
        reason=CANARY,
        figures=CANARY,
        seconds=CANARY,
        error_text=f"not_converged: {CANARY},edge,{CANARY}",
    )
    assert telemetry.validate(EVENT, props) == props
    blob = json.dumps(props)
    assert "ZZ_" not in blob and "zz_alice" not in blob
    assert props["figures"] == 0 and props["reason"] == "other"
    # 异常文字只在码是 not_converged 时才读；读的时候也只认闭表里的项
    flags = pt.unmet_flags("render_failed", "render_failed: edge,gap")
    assert not any(flags.values())
    flags = pt.unmet_flags("not_converged", f"not_converged: {CANARY},edge")
    assert [k for k, v in flags.items() if v] == ["unmet_edge"]
    assert not any(pt.unmet_flags("not_converged", "not_converged: axes changed").values())
    assert not any(pt.unmet_flags("not_converged", None).values())
    assert (
        pt.properties(feature="submission_check", outcome="done", figures=10**9)["figures"] == 100
    )


@pytest.mark.parametrize(
    ("seconds", "bucket"),
    [(0, "lt_1s"), (0.99, "lt_1s"), (1, "1_5s"), (5, "5_30s"), (30, "30_120s"), (120, "gt_120s")],
)
def test_elapsed_buckets(seconds, bucket):
    assert pt.elapsed_bucket(seconds) == bucket


def test_worst_case_payload_fits_the_proxy_body_limit():
    spec = telemetry.EVENTS[EVENT]
    props = {
        k: (
            v["max"]
            if v["kind"] == "int"
            else True
            if v["kind"] == "bool"
            else max(v["values"], key=len)
        )
        for k, v in spec.items()
    }
    assert telemetry.validate(EVENT, props) == props
    payload = {
        "schema_version": 1,
        "distinct_id": "x" * 36,
        "event": EVENT,
        "properties": {**telemetry._auto_props(), **props},
    }
    assert len(json.dumps(payload)) < 8 * 1024 - 1024


# --------------------------------------------------------------------------- 每条付费路由都登记了
def test_every_pro_post_route_is_recorded_or_explicitly_exempt():
    exempt = {
        # 不是一次运行的终点：启动导出任务（终点在导出任务自己的 `export_result`）/ 只查撞名 / 写 PDF 报告（另属一项功能，未纳入）
        "api_pro_submission_check_export_start": "export job; its end is export_result",
        "api_pro_submission_check_color_mode": "setup-page lookup of public journal facts, not a run",
        "api_pro_submission_check_folder": "name-clash query, not a run",
        "api_pro_submission_check_report": "report writing: not part of this event's feature list",
        "api_pro_quick_layout_grid_candidate": "preview of a run the list request already recorded",
    }
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    routes: dict[str, bool] = {}
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        is_pro = any(
            isinstance(d, ast.Call)
            and getattr(d.func, "attr", "") in ("post", "route")
            and d.args
            and (_text(d.args[0]) or "").startswith("/api/pro/")
            for d in fn.decorator_list
        )
        if is_pro:
            routes[fn.name] = any(
                isinstance(d, ast.Call) and getattr(d.func, "id", "") == "_pro_recorded"
                for d in fn.decorator_list
            )
    assert {"api_pro_quick_layout_plan", "api_pro_submission_check_plan"} <= set(routes)
    for name, recorded in routes.items():
        assert recorded or name in exempt, f"{name}：要么挂 _pro_recorded，要么写进豁免表"
        assert not (recorded and name in exempt), name
    assert set(exempt) <= set(routes), "豁免表里有已不存在的路由"


# --------------------------------------------------------------------------- 夹具：真路由
@pytest.fixture
def sent(monkeypatch):
    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    yield box
    telemetry.reset_for_tests()


@pytest.fixture
def spy(monkeypatch):
    calls: list[tuple] = []
    real = telemetry.capture

    def capture(event, properties=None):
        if event == EVENT:
            calls.append((event, properties))
        return real(event, properties)

    monkeypatch.setattr(telemetry, "capture", capture)
    return calls


def consent(box: list) -> None:
    telemetry.set_consent(telemetry.CONSENT_ENABLED)
    assert telemetry.flush(5.0)
    box.clear()


def results(box: list) -> list[dict]:
    assert telemetry.flush(5.0)
    return [p for p in box if p["event"] == EVENT]


def _open(m, figs: Path):
    (figs / "data").mkdir(parents=True, exist_ok=True)
    (figs / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    m.open_project(str(figs))


@pytest.fixture
def api(tmp_path, monkeypatch, sent):
    from tavotto import app as m

    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    # 路由的重活全换成假的：这里只看「每个出口发几条、发什么」
    monkeypatch.setattr(m.engine_quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(m.engine_submissioncheck, "licensed", lambda: True)
    monkeypatch.setattr(m, "_engine_worker", lambda rel_id, safe_only=False: (object(), "stem"))
    monkeypatch.setattr(m, "_specfix_profile", lambda rel_id: m.engine_enginesession.PROFILE_SAFE)
    monkeypatch.setattr(m, "_retire_hot_worker", lambda worker: False)
    monkeypatch.setattr(m.engine_journalfacts_remote, "cached_bundle", lambda jid: None)
    figs = tmp_path / "figures"
    _open(m, figs)
    try:
        yield m, m.app.test_client()
    finally:
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(figs), wait=True)


def _ql_body(n: int = 2) -> dict:
    return {
        "panels": [
            {"key": f"k{i}", "id": f"fig{i}.pdf", "patches": [], "box": [0, 0, 10, 10]}
            for i in range(n)
        ],
        "profile": {"severity": {}},
        "page": {"w": 180, "h": 240, "margin": 5},
    }


def _sc_body(n_canvases: int = 2, per: int = 2) -> dict:
    return {
        "journal_id": "zz-journal",
        "profile": {"severity": {}},
        "canvases": [
            {
                "key": f"c{c}",
                "page": {"w": 180, "h": 240},
                "panels": [
                    {
                        "key": f"c{c}p{i}",
                        "id": f"fig{c}{i}.pdf",
                        "patches": [],
                        "box": [0, 0, 10, 10],
                    }
                    for i in range(per)
                ],
            }
            for c in range(n_canvases)
        ],
    }


def _raises(exc):
    def _f(*a, **k):
        raise exc

    return _f


# --------------------------------------------------------------------------- 一键排版：每个出口恰一条
def test_quick_layout_success_multi_sends_one_done_event(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_quicklayout, "plan", lambda *a, **k: {"ok": True, "panels": []})
    real = pt.event_properties

    def seven_seconds_later(run, outcome, reason, body, now):
        # 耗时钉成 7 秒：慢机器上真实耗时会跨档（#3107 合并组实得 1_5s）。两头必须是同一只单调钟
        assert run.t0 <= now <= time.monotonic()
        return real(run, outcome, reason, body, run.t0 + 7.0)

    monkeypatch.setattr(pt, "event_properties", seven_seconds_later)
    r = client.post(QL_URL, json=_ql_body(3))
    assert r.status_code == 200 and r.get_json()["ok"] is True
    (ev,) = results(sent)
    p = ev["properties"]
    assert (p["feature"], p["outcome"], p["reason"], p["figures"]) == (
        "quick_layout_multi",
        "done",
        "none",
        3,
    )
    assert p["elapsed_bucket"] == "5_30s" and not any(p[k] for k in pt.UNMET_PROPS)
    assert telemetry.validate(EVENT, {k: v for k, v in p.items() if k in telemetry.EVENTS[EVENT]})


def test_quick_layout_success_single_figure_is_the_figure_feature(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(
        m.engine_quicklayout, "plan_figure", lambda *a, **k: {"ok": True, "mode": "figure"}
    )
    assert client.post(QL_URL, json=_ql_body(1)).get_json()["ok"] is True
    (ev,) = results(sent)
    assert (ev["properties"]["feature"], ev["properties"]["figures"]) == ("quick_layout_figure", 1)


def test_quick_layout_not_converged_names_the_metric_classes_only(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    err = quicklayout.QuickLayoutError("not_converged", f"edge,gap,align_top,width,{CANARY}")
    monkeypatch.setattr(m.engine_quicklayout, "plan", _raises(err))
    r = client.post(QL_URL, json=_ql_body())
    assert r.get_json()["code"] == "not_converged"
    (ev,) = results(sent)
    p = ev["properties"]
    assert (p["outcome"], p["reason"]) == ("failed", "not_converged")
    assert {k for k in pt.UNMET_PROPS if p[k]} == {
        "unmet_edge",
        "unmet_gap",
        "unmet_align",
        "unmet_other",
    }
    assert "ZZ_" not in json.dumps(sent) and "zz_alice" not in json.dumps(sent)


@pytest.mark.parametrize(
    "code",
    ["too_few", "invalid_plan", "unavailable", "render_failed", "page_too_small", "pro_outdated"]
    + ["figure_obstacle"],
)
def test_quick_layout_every_engine_failure_code_is_one_event(api, sent, monkeypatch, code):
    m, client = api
    consent(sent)
    monkeypatch.setattr(
        m.engine_quicklayout, "plan", _raises(quicklayout.QuickLayoutError(code, CANARY))
    )
    assert client.post(QL_URL, json=_ql_body()).get_json()["code"] == code
    (ev,) = results(sent)
    assert (ev["properties"]["outcome"], ev["properties"]["reason"]) == ("failed", code)
    assert not any(ev["properties"][k] for k in pt.UNMET_PROPS), "只有 not_converged 才读指标"
    assert "ZZ_" not in json.dumps(sent)


def test_quick_layout_unknown_code_is_other_never_raw(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(
        m.engine_quicklayout, "plan", _raises(quicklayout.QuickLayoutError("zz_secret_code_9k"))
    )
    client.post(QL_URL, json=_ql_body())
    (ev,) = results(sent)
    assert ev["properties"]["reason"] == "other" and "zz_secret" not in json.dumps(sent)


def test_quick_layout_render_failure_is_render_failed(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(
        m.engine_quicklayout, "plan", _raises(pool.WorkerError(CANARY, code="missing_dependency"))
    )
    assert client.post(QL_URL, json=_ql_body()).get_json()["code"] == "render_failed"
    (ev,) = results(sent)
    assert ev["properties"]["reason"] == "render_failed" and "ZZ_" not in json.dumps(sent)


def test_quick_layout_figure_that_cannot_start_is_one_render_failed(api, sent, monkeypatch):
    """#2771 在面板循环里加的出口：一张图起不来就提前回 `render_failed`，引擎根本没被调用；也恰好一条。"""
    m, client = api
    consent(sent)

    def _no_worker(rel_id, safe_only=False):
        raise pool.WorkerError(CANARY, code="missing_dependency")

    monkeypatch.setattr(m, "_engine_worker", _no_worker)
    monkeypatch.setattr(m.engine_quicklayout, "plan", _raises(AssertionError("不该走到引擎")))
    out = client.post(QL_URL, json=_ql_body(3)).get_json()
    assert (out["ok"], out["code"], out["refs"]) == (False, "render_failed", ["k0"])
    (ev,) = results(sent)
    p = ev["properties"]
    assert (p["feature"], p["outcome"], p["reason"], p["figures"]) == (
        "quick_layout_multi",
        "failed",
        "render_failed",
        3,
    )
    assert "ZZ_" not in json.dumps(sent) and "k0" not in json.dumps(sent)


def test_quick_layout_uncaught_exception_is_one_failed_other_and_is_not_swallowed(
    api, sent, monkeypatch
):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_quicklayout, "plan", _raises(RuntimeError(CANARY)))
    r = client.post(
        QL_URL, json=_ql_body()
    )  # 全局处理器把未捕获异常回成 500 JSON：异常没被记录器吞掉
    assert r.status_code == 500 and r.get_json()["code"] == "internal_error"
    (ev,) = results(sent)
    assert (ev["properties"]["outcome"], ev["properties"]["reason"]) == ("failed", "other")
    assert "ZZ_" not in json.dumps(sent)


def test_not_a_run_sends_nothing_gate_engine_and_4xx(api, sent, spy, monkeypatch):
    m, client = api
    consent(sent)
    # 路由门：没授权
    monkeypatch.setattr(m.engine_quicklayout, "licensed", lambda: False)
    assert client.post(QL_URL, json=_ql_body()).get_json() == {"ok": False, "code": "not_licensed"}
    # 引擎里抛的 not_licensed 同样不是一次运行
    monkeypatch.setattr(m.engine_quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(
        m.engine_quicklayout, "plan", _raises(quicklayout.QuickLayoutError("not_licensed"))
    )
    assert client.post(QL_URL, json=_ql_body()).get_json()["code"] == "not_licensed"
    # 请求形状被拒（400）
    assert client.post(QL_URL, json={"panels": "x"}).status_code == 400
    assert client.post(QL_URL, json={**_ql_body(), "profile": {}}).status_code == 400
    assert spy == [] and results(sent) == []


# --------------------------------------------------------------------------- 投稿核对：每个出口恰一条
def test_submission_check_success_counts_panels_across_canvases(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_submissioncheck, "run", lambda *a, **k: {"ok": True})
    assert client.post(SC_URL, json=_sc_body(2, 3)).get_json()["ok"] is True
    (ev,) = results(sent)
    p = ev["properties"]
    assert (p["feature"], p["outcome"], p["reason"], p["figures"]) == (
        "submission_check",
        "done",
        "none",
        6,
    )


@pytest.mark.parametrize("code", ["invalid_plan", "unavailable", "render_failed"])
def test_submission_check_engine_failure_codes(api, sent, monkeypatch, code):
    m, client = api
    consent(sent)
    monkeypatch.setattr(
        m.engine_submissioncheck, "run", _raises(submissioncheck.SubmissionCheckError(code, CANARY))
    )
    assert client.post(SC_URL, json=_sc_body()).get_json()["code"] == code
    (ev,) = results(sent)
    assert (ev["properties"]["feature"], ev["properties"]["reason"]) == ("submission_check", code)
    assert "ZZ_" not in json.dumps(sent)


def test_submission_check_worker_error_and_unknown_journal(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_submissioncheck, "run", _raises(pool.WorkerError(CANARY)))
    assert client.post(SC_URL, json=_sc_body()).get_json()["code"] == "render_failed"
    from tavotto.engine import journals

    monkeypatch.setattr(
        m.engine_submissioncheck, "run", _raises(journals.JournalCatalogError("unknown", CANARY))
    )
    assert client.post(SC_URL, json=_sc_body()).get_json()["code"] == "journal_unknown"
    assert [e["properties"]["reason"] for e in results(sent)] == [
        "render_failed",
        "journal_unknown",
    ]
    assert "ZZ_" not in json.dumps(sent)


def test_submission_check_not_a_run_sends_nothing(api, sent, spy, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_submissioncheck, "licensed", lambda: False)
    assert client.post(SC_URL, json=_sc_body()).get_json()["code"] == "not_licensed"
    monkeypatch.setattr(m.engine_submissioncheck, "licensed", lambda: True)
    monkeypatch.setattr(
        m.engine_submissioncheck,
        "run",
        _raises(submissioncheck.SubmissionCheckError("not_licensed")),
    )
    assert client.post(SC_URL, json=_sc_body()).get_json()["code"] == "not_licensed"
    assert client.post(SC_URL, json={"canvases": "x"}).status_code == 400
    assert client.post(SC_URL, json={**_sc_body(), "profile": {}}).status_code == 400
    assert spy == [] and results(sent) == []


def test_submission_check_uncaught_exception_is_one_failed_other(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_submissioncheck, "run", _raises(RuntimeError(CANARY)))
    r = client.post(SC_URL, json=_sc_body())  # 全局处理器把未捕获异常回成 500 JSON
    assert r.status_code == 500 and r.get_json()["code"] == "internal_error"
    (ev,) = results(sent)
    assert (ev["properties"]["outcome"], ev["properties"]["reason"]) == ("failed", "other")


# --------------------------------------------------------------------------- 闸门
def _run_both(m, client, monkeypatch):
    monkeypatch.setattr(m.engine_quicklayout, "plan", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(m.engine_submissioncheck, "run", lambda *a, **k: {"ok": True})
    assert client.post(QL_URL, json=_ql_body()).status_code == 200
    assert client.post(SC_URL, json=_sc_body()).status_code == 200


def test_no_consent_sends_nothing_and_does_not_even_call_capture(api, sent, spy, monkeypatch):
    m, client = api
    _run_both(m, client, monkeypatch)  # unset
    telemetry.set_consent(telemetry.CONSENT_DISABLED)
    _run_both(m, client, monkeypatch)
    assert spy == [] and results(sent) == []


def test_an_expired_consent_version_sends_nothing(api, sent, spy, monkeypatch):
    m, client = api
    telemetry._save(
        {
            "consent": "enabled",
            "consent_version": telemetry.CONSENT_VERSION - 1,
            "install_id": "i" * 36,
        }
    )
    _run_both(m, client, monkeypatch)
    assert spy == [] and results(sent) == []


def test_the_hard_switch_beats_consent(api, sent, spy, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    _run_both(m, client, monkeypatch)
    assert spy == [] and results(sent) == []


def test_with_consent_the_same_calls_send_two_events(api, sent, spy, monkeypatch):
    """反证上面三条的「零」是闸门造成的，不是路由根本不发。"""
    m, client = api
    consent(sent)
    _run_both(m, client, monkeypatch)
    assert [e["properties"]["feature"] for e in results(sent)] == [
        "quick_layout_multi",
        "submission_check",
    ]


@pytest.fixture
def stage_project(api):
    m, _client = api
    root = onboardingstage.stage_root()
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="zz9k-", dir=root))
    m.reset_projects()  # 舞台副本成为唯一（默认）项目
    _open(m, path)
    yield path
    m.reset_projects()
    shutil.rmtree(path, ignore_errors=True)


def test_a_stage_copy_project_sends_nothing(api, sent, spy, monkeypatch, stage_project):
    m, client = api
    consent(sent)
    assert onboardingstage.is_stage_path(stage_project)
    _run_both(m, client, monkeypatch)
    assert spy == [] and results(sent) == []


def test_a_recorder_that_explodes_never_changes_the_response(api, sent, monkeypatch):
    m, client = api
    consent(sent)
    monkeypatch.setattr(m.engine_quicklayout, "plan", lambda *a, **k: {"ok": True, "panels": [1]})
    base = client.post(QL_URL, json=_ql_body())
    before = (base.status_code, base.get_json())
    boom = _raises(RuntimeError("telemetry down"))
    for target in (
        (telemetry, "capture"),
        (pt, "properties"),
        (pt, "verdict"),
        (pt, "event_properties"),
    ):
        with monkeypatch.context() as mp:
            mp.setattr(*target, boom)
            r = client.post(QL_URL, json=_ql_body())
            assert (r.status_code, r.get_json()) == before, target
    # 失败结局 + 记录器炸：失败响应同样原样返回
    monkeypatch.setattr(
        m.engine_quicklayout, "plan", _raises(quicklayout.QuickLayoutError("too_few"))
    )
    plain = client.post(QL_URL, json=_ql_body()).get_json()
    monkeypatch.setattr(telemetry, "capture", boom)
    assert client.post(QL_URL, json=_ql_body()).get_json() == plain
    # 未捕获异常 + 记录器炸：回的仍是原来那个异常的 500，不是记录器的
    monkeypatch.setattr(m.engine_quicklayout, "plan", _raises(ValueError("original")))
    r = client.post(QL_URL, json=_ql_body())
    assert r.status_code == 500 and "original" in r.get_json()["error"]


def test_the_decorator_keeps_the_view_name_and_http_exceptions_are_not_runs(api, sent, spy):
    m, client = api
    consent(sent)
    assert m.api_pro_quick_layout_plan.__name__ == "api_pro_quick_layout_plan"
    from werkzeug.exceptions import BadRequest

    @m._pro_recorded("quick_layout")
    def view():
        raise BadRequest()

    with m.app.test_request_context(QL_URL, method="POST", json={}):
        with pytest.raises(BadRequest):
            view()
    assert spy == []
