"""真安装包里，worker 找得到随包中文字体，并在看不到系统中文字体时用它画出汉字（ADR 0045 §8；只在 Windows Lab 上跑）。

源码树、wheel、CI 产物冒烟都验不了这一点：CI 的 Windows / macOS runner 有系统中文字体，覆盖闸门判「画得全」，
随包 Noto 根本不注册。这里装一份真的发行安装包（Lab 的 `cache\\packages\\` 里经维护者核过散列的那份），用安装目录里的
**内置 runtime** 加载**安装目录里**的 `overrides.py`，只在这个进程里把 matplotlib 注册表的系统字体剥掉（不动系统），
再画带汉字的图：

* **量的对象**：安装目录里那份 `overrides` 的 `_bundled_paths()`、回退尾巴，以及用尾巴画出的 PDF / PNG。
* **判据**：字体目录在安装目录里、四张 Noto 的 sha256 与 allowlist 相符；尾巴里有随包 Noto；画图时没有任何
  「Glyph … missing」告警；PDF 里嵌的是 NotoSansSC / NotoSerifSC。

进门干净、出门干净：开头 HKCU 已有 Tavotto 卸载项就跳过（不覆盖别人的装机）；结尾不论成败都卸掉，并断言卸载项已消失。
不在 Windows、或 Lab 的安装包没放好（文件 + 纯 64 位小写散列的 `.sha256`），就跳过。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
#: Lab 的布局：仓库在 `<lab>\\repo`，安装包在 `<lab>\\cache\\packages`
PACKAGES = ROOT.parent / "cache" / "packages"
SETUP_GLOB = "Tavotto-*-Windows-Setup.exe"
SETUP_RE = re.compile(r"Tavotto-(\d+\.\d+\.\d+)-Windows-Setup\.exe")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
NOTO = ("NotoSansSC-Regular", "NotoSansSC-Bold", "NotoSerifSC-Regular", "NotoSerifSC-Bold")

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="只在 Windows Lab 上跑（装真安装包）"
)

PROBE = r"""
import hashlib, json, os, sys, warnings
sys.path.insert(0, ENGINE_DIR)
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager as fm
import matplotlib.pyplot as plt

# 只在本进程里剥掉系统字体：注册表里只留 matplotlib 自带的（系统本身不动）
data = os.path.abspath(os.path.join(matplotlib.get_data_path(), "fonts"))
fm.fontManager.ttflist[:] = [e for e in fm.fontManager.ttflist if os.path.abspath(str(e.fname)).startswith(data)]
if hasattr(fm.fontManager._findfont_cached, "cache_clear"):
    fm.fontManager._findfont_cached.cache_clear()

# 按文件路径装**安装目录里**那份 overrides（不靠 sys.path 的顶层名字：内置 runtime 的 site-packages 里
# 可能有同名的第三方包，worker 自己也是按路径装进私有包的，见 worker.py 顶部说明）
import importlib.util
_spec = importlib.util.spec_from_file_location("overrides", os.path.join(ENGINE_DIR, "overrides.py"))
overrides = importlib.util.module_from_spec(_spec)
sys.modules["overrides"] = overrides
_spec.loader.exec_module(overrides)

if not hasattr(overrides, "_bundled_paths"):
    # 诊断：安装目录里这份 overrides.py 到底是哪一版
    with open(_spec.origin, "rb") as fh:
        _raw = fh.read()
    raise SystemExit("overrides 没有 _bundled_paths: " + json.dumps({
        "file": _spec.origin,
        "sha16": hashlib.sha256(_raw.replace(b"\r\n", b"\n")).hexdigest()[:16],
        "bytes": len(_raw),
        "has_cjk_fallback_tail": b"def cjk_fallback_tail" in _raw,
        "has_BUNDLED": b"BUNDLED_CJK_FAMILIES" in _raw,
    }))

fonts_dir, allowlist = overrides._bundled_paths()
with open(allowlist, encoding="utf-8") as fh:
    faces = json.load(fh)["faces"]
shas = {}
for key in NOTO:
    f = faces[key]
    p = os.path.join(fonts_dir, *str(f["file"]).split("/"))
    with open(p, "rb") as fh:
        shas[key] = hashlib.sha256(fh.read()).hexdigest() == f["sha256"]
tail = list(overrides.fallback_tail())

plt.rcParams["pdf.fonttype"] = 42
fig, ax = plt.subplots(figsize=(3, 2))
fam = ["DejaVu Sans", *tail]
ax.set_title("处理组 对照", fontfamily=fam)
ax.set_xlabel("剂量 (mg)", fontfamily=fam, fontweight="bold")
ax.plot([1, 2, 3], [2, 4, 3])
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    fig.savefig(os.path.join(OUT, "probe.pdf"))
    fig.savefig(os.path.join(OUT, "probe.png"), dpi=80)
missing = [str(w.message) for w in caught if "missing from" in str(w.message)]
with open(os.path.join(OUT, "probe.pdf"), "rb") as fh:
    pdf = fh.read()
print(json.dumps({
    "overrides": os.path.abspath(overrides.__file__),
    "fonts_dir": os.path.abspath(fonts_dir),
    "sha_ok": shas,
    "tail": tail,
    "missing": missing,
    "pdf_noto": sorted({k for k in ("NotoSansSC", "NotoSerifSC") if k.encode() in pdf}),
    "png_bytes": os.path.getsize(os.path.join(OUT, "probe.png")),
}))
"""


def _installs() -> list[dict]:
    import winreg

    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            with winreg.OpenKey(root, name) as k:
                vals = {"key": name}
                for v in ("DisplayName", "DisplayVersion", "InstallLocation"):
                    try:
                        vals[v] = winreg.QueryValueEx(k, v)[0]
                    except OSError:
                        pass
            if str(vals.get("DisplayName", "")).startswith("Tavotto"):
                vals["InstallLocation"] = str(vals.get("InstallLocation", "")).strip('"')
                out.append(vals)
    return out


def _version(setup: Path) -> tuple[int, ...] | None:
    m = SETUP_RE.fullmatch(setup.name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _staged_setup() -> Path | None:
    """`cache\\packages\\` 里散列对得上的发行安装包中**版本最高**的那一份（目录里还放着旧版本的包，按文件名排序会取到
    旧的——Lab run 20261207T050939Z-413e59 装成了 0.18.0）。"""
    staged = []
    for setup in PACKAGES.glob(SETUP_GLOB):
        want = setup.with_name(setup.name + ".sha256")
        if _version(setup) is None or not want.is_file():
            continue
        if (
            hashlib.sha256(setup.read_bytes()).hexdigest()
            == want.read_text(encoding="ascii").strip().lower()
        ):
            staged.append(setup)
    return max(staged, key=_version, default=None)


def _uninstall(entries: list[dict]) -> None:
    import winreg

    for ent in entries:
        u = Path(ent["InstallLocation"]) / "uninstall.exe"
        if not u.exists():
            # 安装目录已随 run 的临时目录删掉、只剩卸载项（本用例自己的残留才会走到这里）：删掉这个孤儿键
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, f"{UNINSTALL_KEY}\\{ent['key']}")
            continue
        if u.exists():
            subprocess.run([str(u), "/S"], capture_output=True, timeout=600)
            for _ in range(240):  # NSIS 卸载器会从 %TEMP% 重新拉起自己：等目录真的没了
                if not u.exists():
                    break
                time.sleep(0.5)


def test_the_installed_worker_draws_chinese_with_the_bundled_noto(tmp_path):
    setup = _staged_setup()
    if setup is None:
        pytest.skip(f"{PACKAGES} 里没有放好的安装包（{SETUP_GLOB} + 纯散列 .sha256）")
    # 本用例自己上一次没卸干净的（装在 run 的 pytest 临时目录里）先清掉；别人的装机一律不碰
    _uninstall([e for e in _installs() if "pytest-of-" in e["InstallLocation"]])
    others = _installs()
    if others:
        pytest.skip(f"这台机器上已经装着 Tavotto：不覆盖别人的装机 {others}")
    target = tmp_path / "app"
    try:
        proc = subprocess.run([str(setup), "/S", f"/D={target}"], capture_output=True, timeout=900)
        assert proc.returncode == 0, f"安装程序退出码 {proc.returncode}"
        mine = _installs()
        assert len(mine) == 1, mine
        want_version = ".".join(map(str, _version(setup)))
        assert mine[0].get("DisplayVersion") == want_version, (setup.name, mine)
        inst = Path(mine[0]["InstallLocation"])
        engines = [p for p in inst.rglob("overrides.py") if p.parent.name == "engine"]
        assert len(engines) == 1, engines
        manifests = sorted(inst.rglob("runtime-manifest.json"))
        assert manifests, "安装目录里没有内置 runtime"
        runtime_py = manifests[0].parent / "python.exe"
        assert runtime_py.is_file(), runtime_py
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        code = (
            f"ENGINE_DIR = {str(engines[0].parent)!r}\nOUT = {str(out_dir)!r}\nNOTO = {NOTO!r}\n"
            + PROBE
        )
        run = subprocess.run(
            [str(runtime_py), "-I", "-B", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=600,
            env={
                "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", r"C:\Windows"),
                "MPLCONFIGDIR": str(tmp_path / "mpl"),
                "PYTHONIOENCODING": "utf-8",
                "TEMP": str(tmp_path),
                "TMP": str(tmp_path),
            },
        )
        # Lab 的汇总只留断言信息的开头：先放最后一行（真正的异常），再放尾巴
        err, out = run.stderr or "", run.stdout or ""
        last = (err.strip().splitlines() or [""])[-1]
        assert run.returncode == 0, f"rc={run.returncode} {last} | out={out[-500:]} | {err[-2500:]}"
        got = json.loads(out.strip().splitlines()[-1])
        print(json.dumps(got, ensure_ascii=False))
        fonts = Path(got["fonts_dir"])
        assert fonts.is_relative_to(inst) and fonts.parts[-2:] == ("resources", "fonts"), got
        assert all(got["sha_ok"].values()), got["sha_ok"]
        assert {"Noto Sans SC", "Noto Serif SC"} <= set(got["tail"]), got["tail"]
        assert got["missing"] == [], got["missing"]
        assert got["pdf_noto"], "PDF 里没有嵌随包 Noto"
        assert got["png_bytes"] > 1000
    finally:
        _uninstall(_installs())
        # 卸载器从 %TEMP% 重新拉起自己、异步删卸载项：等它删完（最多 2 分钟）
        for _ in range(240):
            if not _installs():
                break
            time.sleep(0.5)
        shutil.rmtree(target, ignore_errors=True)
        # 仍有本用例的卸载项而安装目录已不在：孤儿键，删掉（出门干净）；别人的不碰
        _uninstall([e for e in _installs() if "pytest-of-" in e["InstallLocation"]])
    assert _installs() == [], "卸载后 HKCU 仍有 Tavotto 卸载项"
