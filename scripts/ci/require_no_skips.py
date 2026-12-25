#!/usr/bin/env python3
"""读 pytest 的 JUnit 报告：一条没跑、或有任何一条跳过，就以非零退出。

用在「跳过等于没验」的步骤后面：pytest 对全部跳过的文件照样返回 0。

用法：
    python scripts/ci/require_no_skips.py report.xml
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def problems(report: str) -> list[str]:
    cases = list(ET.parse(report).getroot().iter("testcase"))
    if not cases:
        return ["一条用例都没有收集到"]
    found = []
    for case in cases:
        skipped = case.find("skipped")
        if skipped is not None:
            found.append(f"{case.get('name')}：{skipped.get('message', '')}")
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(argv[0])
    for line in found:
        print(f"::error::不允许跳过：{line}")
    if not found:
        print("全部用例真跑，没有跳过")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
