"""「这是不是官方冻结产物」的**唯一判据**（ADR 0193 §三 修订 / ADR 0198 §八 修订 / ADR 0008 修订）。

纯标准库：Flask 侧（`license` / `prohost` / `proinstall` / `app` 入口）与打包侧（`scripts/build_channel.py`、`packaging/tavotto.spec`）
读同一份常量。**主语是「这个进程是不是 PyInstaller 冻结出来的」**，不是环境变量、不是数据目录里的任何文件。

取值（`frozen` = `sys.frozen`，PyInstaller 的冻结进程恒为真）：

| 形态                                   | frozen | 标记模块          | `is_release_build()` | 开发授权开关 | `--insecure-no-auth` |
| -------------------------------------- | ------ | ----------------- | -------------------- | ------------ | -------------------- |
| 源码 checkout / pytest / `./run.sh`    | 假     | 无                | 假                   | 认           | 认                   |
| pip / PyPI wheel、editable             | 假     | 无                | 假                   | 认           | 认                   |
| 桌面冻结产物（正式发行链）             | 真     | `release`         | **真**               | 不认         | 拒绝启动             |
| 冻结产物但标记缺失 / 损坏 / 不是编进包的 | 真     | 无 / 非法         | **真**（fail closed）| 不认         | 拒绝启动             |
| 验收构建（只有 CI 的 e2e 产物声明）    | 真     | `acceptance`      | 假                   | **不认**     | 认                   |

* **标记编进 PYZ**：`packaging/tavotto.spec` 生成一个顶层模块 `_tavotto_build_channel`（见 `scripts/build_channel.py`）并列进 hiddenimports，
  所以它在 exe 的字节码归档里，**不是安装目录里的散文件**（Windows 按用户安装时 `_internal/` 用户可写，丢个文件就能翻）。
  运行时只认**由冻结装载器（`PyiFrozenLoader`）装载**的那一份；`PYTHONPATH` / 当前目录里碰巧有同名模块不算。
* **验收种类只放开 `--insecure-no-auth`**：授权 / 高级版的三个开发开关（`TAVOTTO_LICENSE_TEST_PUBKEY`、`TAVOTTO_PRO_DIR`、
  `TAVOTTO_PRO_TEST_RELEASE_PUBKEY`）在**任何冻结产物**里都不认——它们只给源码形态的开发 / 联调（`scripts/winlab/pro_smoke.py` 就是源码形态）。
* wheel 判「非发行」：AGPL 源码本来就能改，wheel 里的标记文件在用户可写的 site-packages 里没有任何防护力，反而会挡住
  `package_smoke` 这类对 wheel 做的联调。目标是「官方冻结产物不能靠环境变量绕过」，wheel 上的残留写在 ADR 0193 修订节里。

**产品通道是另一件事**（ADR 0234）：`stable` / `beta` 说的是「这是正式版还是测试版应用」（标识、名字、数据目录），上面的构建种类说的是
「开发开关认不认」。两者写在同一个标记模块的两个变量里、各自独立：测试版同样是发行构建。运行时只从标记读，不看环境变量 / 命令行 / 配置；
源码树与读不出合法值一律 `stable`（`build_desktop.py` 用 `--product-channel-selftest` 核真产物，标记没带上的测试版发不出去）。
消费方不直接调这里，经 `engine/brand.py` 的派生值。
"""

from __future__ import annotations

import importlib
import sys

#: 打包时生成、编进 PYZ 的顶层模块名（只此一处；`scripts/build_channel.py` 与 spec 经它写、本模块经它读）
MARKER_MODULE = "_tavotto_build_channel"
#: 标记模块里的变量名
MARKER_ATTR = "CHANNEL"
CHANNEL_RELEASE = "release"
#: 验收构建：只有 CI 的 e2e / 验收产物声明；正式发行链（`build_desktop.py`）拒绝它
CHANNEL_ACCEPTANCE = "acceptance"
CHANNELS = (CHANNEL_RELEASE, CHANNEL_ACCEPTANCE)
#: 打包时声明验收种类的环境变量（只在构建机上读，运行时不读）
ENV_BUILD_CHANNEL = "TAVOTTO_BUILD_CHANNEL"

#: 产品通道（ADR 0234）：标记模块里的变量名、闭集、打包时声明它的环境变量（只在构建机上读，运行时不读）
PRODUCT_MARKER_ATTR = "PRODUCT_CHANNEL"
PRODUCT_STABLE = "stable"
PRODUCT_BETA = "beta"
PRODUCT_CHANNELS = (PRODUCT_STABLE, PRODUCT_BETA)
ENV_PRODUCT_CHANNEL = "TAVOTTO_PRODUCT_CHANNEL"

#: PyInstaller 冻结导入器 / 装载器的类名前缀（6.x 里装载器叫 `PyiFrozenLoader`，查找器叫 `PyiFrozenImporter`）；标记模块必须由它装载。
#: 前缀对不上时按「没有标记」处理 = 发行（fail closed）；真冻结探针（`--build-channel-selftest`）在构建与 CI 里会先红。
_FROZEN_LOADER_PREFIX = "PyiFrozen"

_UNSET = object()


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _marker_value(attr: str, allowed: tuple[str, ...]) -> str | None:
    """冻结包里编进去的标记模块的一个变量；没有 / 不是冻结导入器装的 / 值不在闭集 = None。永不抛。"""
    try:
        mod = importlib.import_module(MARKER_MODULE)
    except Exception:  # noqa: BLE001 — 缺失 / 损坏一律当没有标记（fail closed 到发行）
        return None
    loader = getattr(getattr(mod, "__spec__", None), "loader", None)
    if not type(loader).__name__.startswith(_FROZEN_LOADER_PREFIX):
        return None
    value = getattr(mod, attr, None)
    return value if value in allowed else None


def _marker_channel() -> str | None:
    """构建种类标记（`release` / `acceptance`）；读不出 = None。"""
    return _marker_value(MARKER_ATTR, CHANNELS)


def product_channel() -> str:
    """产品通道（`stable` / `beta`）。只有冻结产物可能是 `beta`；源码 / wheel / 读不出一律 `stable`。"""
    if not is_frozen():
        return PRODUCT_STABLE
    return _marker_value(PRODUCT_MARKER_ATTR, PRODUCT_CHANNELS) or PRODUCT_STABLE


def is_release_build(*, frozen: object = _UNSET, marker: object = _UNSET) -> bool:
    """官方发行构建？冻结且没有声明验收种类 = 真；源码 / wheel = 假。`frozen` / `marker` 只给判据自身的测试注入。"""
    fro = is_frozen() if frozen is _UNSET else bool(frozen)
    if not fro:
        return False
    chan = _marker_channel() if marker is _UNSET else marker
    return chan != CHANNEL_ACCEPTANCE


def dev_licensing_allowed() -> bool:
    """授权 / 高级版的开发开关（测试公钥、`TAVOTTO_PRO_DIR`、测试发布公钥）认不认：只有非冻结形态认。"""
    return not is_frozen()


def insecure_no_auth_allowed() -> bool:
    """`--insecure-no-auth` / `TAVOTTO_INSECURE_NO_AUTH=1` 能不能用：发行构建不能，源码与验收构建可以。"""
    return not is_release_build()
