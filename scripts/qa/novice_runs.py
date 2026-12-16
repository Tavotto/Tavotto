"""新手夜跑（`scripts/novice_walk.py`）运行目录的读取：collect 与 health 共用，只读，不改任何运行产物。

运行目录结构（`~/TavottoNovice/<YYYYMMDD-HHMMSS>/`）：

    results.json            逐任务一行；没跑起来的行只有 ``id`` 与 ``failure``
    report.md               人读的汇总（第一行 ``# AI 新用户试用 …``，合计行以「做成 」开头）
    shots/<任务>/NN.png     每步截图
    <任务>-backend.log 等    各任务的日志；``exports/<任务>/`` 是导出留存（新）

旧运行（12-12～12-14 六任务）没有 ``metrics``，12-15 起才有；这里一律用 ``.get``，缺什么就当没有。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_RUN_NAME = re.compile(r"^(\d{8})-(\d{6})$")


@dataclass
class Run:
    path: Path
    started: datetime
    #: results.json 的解析结果；None = 文件不存在或不是合法 JSON 列表
    rows: list[dict] | None
    #: 为什么读不出（缺文件 / 损坏 / 不是列表），health 用来说人话
    problem: str | None = None
    has_report: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def day(self) -> str:
        return self.started.strftime("%Y-%m-%d")

    @property
    def ran(self) -> list[dict]:
        """真跑起来的任务行（有 verdict）；``failure`` 行不算。"""
        return [r for r in (self.rows or []) if isinstance(r, dict) and "failure" not in r]

    @property
    def valid(self) -> bool:
        """有效运行日的口径：results.json 读得出，且至少一个任务真的跑起来并有判定。"""
        return any(isinstance(r.get("verdict"), dict) for r in self.ran)


def parse_started(name: str) -> datetime | None:
    m = _RUN_NAME.match(name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def load_run(path: Path) -> Run | None:
    """读一个运行目录；名字不是时间戳的目录不是运行目录，返回 None。"""
    started = parse_started(path.name)
    if started is None or not path.is_dir():
        return None
    res = path / "results.json"
    rows: list[dict] | None = None
    problem: str | None = None
    if not res.is_file():
        problem = "没有 results.json"
    else:
        try:
            data = json.loads(res.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problem = "results.json 读不出来（损坏或编码不对）"
        else:
            if isinstance(data, list):
                rows = data
                if not rows:
                    problem = "results.json 是空的（一个任务也没有）"
            else:
                problem = "results.json 不是任务列表"
    return Run(path, started, rows, problem, (path / "report.md").is_file())


def discover(paths: list[Path]) -> list[Run]:
    """每个参数可以是一个运行目录，也可以是装着很多运行目录的根；按开始时间升序，重复的只留一份。"""
    seen: dict[Path, Run] = {}
    for p in paths:
        p = Path(p).expanduser()
        cands = [p] if parse_started(p.name) else (sorted(p.iterdir()) if p.is_dir() else [])
        for c in cands:
            if (run := load_run(c)) is not None:
                seen[c.resolve()] = run
    return sorted(seen.values(), key=lambda r: r.started)
