#!/usr/bin/env python3
"""生成应用内更新的差异包（ADR 0258）：旧版安装树 + 差异包 = 逐字节相同的新版安装树。

    python scripts/make_update_delta.py --old <旧树> --new <新树> --from 1.1.1 --to 1.1.2 \
        --platform windows-x86_64 [--setup <换文件的小安装程序>] --full-size <整包字节数> --out out/

差异包是一个不压缩的 tar：第一个条目是 `delta.json`（新树的完整清单），其后是各文件的 zstd 差异块，Windows 另带
`setup.exe`。清单逐文件写 sha256；整个 tar 由更新器私钥签名（签名在发布流程里做，这里不碰私钥）。

写出之后**当场用旧树还原一遍、与新树整棵比对**，对不上就删掉产物并失败。差异包超过整包一半时不产出（退出码 3）：
省不了多少下载量，不值得多一条路。zstd 用命令行版（发布机自带），客户端用同一格式的库解。
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

FORMAT = 1
MANIFEST = "delta.json"
SETUP = "setup.exe"
PLATFORMS = ("darwin-aarch64", "darwin-x86_64", "windows-x86_64")
#: 差异包超过整包的这个比例就不产出
MAX_RATIO = 0.5
TOO_BIG = 3
#: macOS 的公证票据。更新包里的 .app 有，从 DMG 装的没有（票据钉在 DMG 上）：不能指望用户本机有它，一律整份带上
TICKET = "Contents/CodeResources"
#: 前端产物的文件名带内容哈希，每版都变：去掉哈希后同名的旧文件拿来做底
HASHED = re.compile(r"[-.][A-Za-z0-9_-]{8,}(?=\.[a-z0-9]+$)")


def delta_name(app: str, old: str, new: str, platform: str) -> str:
    """文件名进签名的 trusted comment，客户端据此核对「从哪版到哪版、哪个平台」。"""
    return f"{app.replace(' ', '-')}_{old}_to_{new}_{platform}.delta"


def _sha(path: Path) -> str:
    h = hashlib.sha256()  # 仓库支持到 Python 3.10，没有 hashlib.file_digest
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def scan(root: Path) -> dict[str, dict]:
    """整棵树：文件（摘要、大小、权限、修改时间）、链接、空目录。

    读不到不等于没有：根不是目录、任何一层列不出来、整棵树是空的，都直接抛错。否则生成和
    核对用的是同一份缺漏的清单，残缺的包也能核对通过。
    """

    def fail(error: OSError) -> None:
        raise error

    out: dict[str, dict] = {}
    for d, dirs, files in os.walk(root, onerror=fail):
        here = Path(d)
        links = [n for n in dirs if (here / n).is_symlink()]
        dirs[:] = [n for n in dirs if n not in links]
        rel = here.relative_to(root).as_posix()
        if not dirs and not files and not links and rel != ".":
            out[rel] = {"dir": True}
        for n in files + links:
            p = here / n
            key = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[key] = {"link": os.readlink(p)}
            else:
                st = p.stat()
                out[key] = {
                    "sha256": _sha(p),
                    "size": st.st_size,
                    "mode": stat.S_IMODE(st.st_mode),
                    # 包里有按源文件时间判断新旧的 .pyc：时间变了 Python 会往 .app 里重写，签名就坏了
                    "mtime": int(st.st_mtime),
                }
    if not out:
        raise ValueError(f"安装树是空的：{root}")
    return dict(sorted(out.items()))


def _zstd(work: Path, tag: str, flags: list[str], base: Path | None, src: Path, dst: Path) -> None:
    """在 `work` 里跑一次 zstd。Windows 上的命令行版按本机代码页读参数，打不开中文路径：
    名字不全是 ASCII 的文件先在 `work` 里换成 `tag` 开头的名字，`work` 自己用相对名。"""
    made: list[Path] = []

    def name(path: Path, role: str, *, read: bool = True) -> str:
        if path.parent == work and path.name.isascii():
            return path.name
        if str(path.absolute()).isascii():
            return str(path.absolute())
        near = work / f"{tag}.{role}"
        made.append(near)
        if read:
            shutil.copyfile(path, near)
        return near.name

    try:
        args = [f"--patch-from={name(base, 'base')}"] if base else []
        out = name(dst, "out", read=False)
        cmd = ["zstd", "-q", "-f", *flags, *args, name(src, "in"), "-o", out]
        r = subprocess.run(cmd, capture_output=True, cwd=work)
        if r.returncode:
            raise RuntimeError(r.stderr.decode(errors="replace")[:300])
        if (work / out) != dst and not Path(out).is_absolute():
            shutil.move(work / out, dst)
    finally:
        for p in made:
            p.unlink(missing_ok=True)


def plan(old: dict[str, dict], new: dict[str, dict]) -> dict[str, dict]:
    """每个新文件从哪来：`copy`（旧树里有同样内容）、`blob` + `base`（对着旧文件的差异）、只有 `blob`（全新）。"""
    old = {k: e for k, e in old.items() if k != TICKET}
    by_sha = {e["sha256"]: k for k, e in reversed(old.items()) if "sha256" in e}
    stems = collections.defaultdict(list)
    for k, e in old.items():
        if e.get("size"):
            stems[HASHED.sub("", k)].append(k)
    out: dict[str, dict] = {}
    blobs = 0
    for k, e in new.items():
        e = dict(e)
        if "sha256" in e:
            if e["sha256"] in by_sha:
                e["copy"] = by_sha[e["sha256"]]
            else:
                e["blob"] = f"{blobs}.zst"
                blobs += 1
                base = (
                    k
                    if old.get(k, {}).get("size")
                    else min(
                        stems.get(HASHED.sub("", k), []),
                        key=lambda c: abs(old[c]["size"] - e["size"]),
                        default=None,
                    )
                )
                if base:
                    e["base"] = base
                    e["base_sha256"] = old[base]["sha256"]
        out[k] = e
    return out


def build(
    old: Path, new: Path, out: Path, meta: dict, setup: Path | None = None, jobs: int = 4
) -> dict:
    files = plan(scan(old), scan(new))
    head = {"format": FORMAT, **meta, "files": files}
    if setup:
        head["setup_sha256"] = _sha(setup)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)

        def one(item: tuple[str, dict]) -> None:
            k, e = item
            base = old / e["base"] if "base" in e else None
            _zstd(work, e["blob"], ["-19"], base, new / k, work / e["blob"])

        # 大的先做，省得最后只剩一个大文件独占
        todo = sorted((i for i in files.items() if "blob" in i[1]), key=lambda i: -i[1]["size"])
        with ThreadPoolExecutor(jobs) as ex:
            list(ex.map(one, todo))
        (work / MANIFEST).write_text(
            json.dumps(head, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        members = [(work / MANIFEST, MANIFEST)]
        if setup:
            members.append((setup, SETUP))
        members += [(work / e["blob"], e["blob"]) for _, e in todo]
        with tarfile.open(out, "w", format=tarfile.USTAR_FORMAT) as tar:
            for path, name in members:
                # 时间、属主归零：同样的输入产出同样的包
                info = tarfile.TarInfo(name)
                info.size = path.stat().st_size
                with open(path, "rb") as f:
                    tar.addfile(info, f)
    return head


def _safe(rel: str) -> str:
    p = PurePosixPath(rel)
    if p.is_absolute() or not p.parts or ".." in p.parts or "\\" in rel or ":" in rel:
        raise ValueError(f"清单里的路径不合法：{rel}")
    return rel


def restore(old: Path, delta: Path, out: Path, jobs: int = 4) -> dict:
    """参考实现，发布时自检用；客户端是 `src-tauri` 里的同一套规则。`out` 必须还不存在。"""
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        with tarfile.open(delta, "r:") as tar:
            tar.extractall(work, filter="data")
        head = json.loads((work / MANIFEST).read_text(encoding="utf-8"))
        if head["format"] != FORMAT:
            raise ValueError(f"不认识的差异包格式 {head['format']}")
        files = head["files"]
        for k, e in files.items():
            ((out / _safe(k)) if e.get("dir") else (out / _safe(k)).parent).mkdir(
                parents=True, exist_ok=True
            )

        def one(item: tuple[str, dict]) -> None:
            k, e = item
            target = out / k
            if e.get("dir") or "link" in e:
                return
            if "copy" in e:
                shutil.copyfile(old / _safe(e["copy"]), target)
            else:
                base = old / _safe(e["base"]) if "base" in e else None
                _zstd(work, e["blob"], ["-d", "--long=31"], base, work / e["blob"], target)
            if _sha(target) != e["sha256"]:
                raise ValueError(f"还原出来的内容不对：{k}")
            os.chmod(target, e["mode"])
            os.utime(target, (e["mtime"], e["mtime"]))

        with ThreadPoolExecutor(jobs) as ex:
            list(ex.map(one, files.items()))
        # 链接最后建：先建的话，后面的写入可能顺着链接写到别处
        for k, e in files.items():
            if "link" in e:
                os.symlink(e["link"], out / k)
    return head


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--old", required=True, type=Path)
    ap.add_argument("--new", required=True, type=Path)
    ap.add_argument("--from", dest="from_", required=True, help="旧版本号")
    ap.add_argument("--to", required=True, help="新版本号")
    ap.add_argument("--platform", required=True, choices=PLATFORMS)
    ap.add_argument("--app", default="Tavotto", help="应用名（测试版不同）")
    ap.add_argument("--setup", type=Path, help="Windows：只换文件的小安装程序（已签名）")
    ap.add_argument("--full-size", required=True, type=int, help="整包字节数，用来判断值不值得")
    ap.add_argument("--out", required=True, type=Path, help="输出目录")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    if (a.platform == "windows-x86_64") != bool(a.setup):
        raise SystemExit("Windows 的差异包必须带 --setup，其他平台不许带")
    if a.from_ == a.to:
        raise SystemExit("新旧版本号相同")

    out = a.out / delta_name(a.app, a.from_, a.to, a.platform)
    meta = {"from": a.from_, "to": a.to, "platform": a.platform}
    try:
        build(a.old, a.new, out, meta, a.setup, a.jobs)
        size = out.stat().st_size
        if size > a.full_size * MAX_RATIO:
            out.unlink()
            print(f"差异包 {size:,} 字节，超过整包的一半：不产出，用户走整包")
            return TOO_BIG
        with tempfile.TemporaryDirectory(dir=a.out) as tmp:
            back = Path(tmp) / "tree"
            restore(a.old, out, back, a.jobs)
            if scan(back) != scan(a.new):
                raise RuntimeError("还原出来的整棵树与新版不一致")
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    print(f"✓ {out.name}：{size:,} 字节（整包的 {size / a.full_size:.0%}），还原核对一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
