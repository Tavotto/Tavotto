"""线上内容的校验与签名（ADR 0257）。只在维护者本机用；不上传任何东西。

    python scripts/online_content.py check
    python scripts/online_content.py sign --key <私钥文件> --key-id prod-1 --out content.signed.json

内容源是 `services/online_content/content.json`。改内容 = 改它并把 `rev` 加一；动了 `recommend.order` 要先过推荐考卷
（`pytest tests/test_ai_data_purpose.py`，它会按待上线的顺序再考一遍）。签完用应用自己的
`onlinecontent.parse` 重新验一遍才落盘：公钥对不上、内容不合格都不产出文件。
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
SOURCE = ROOT / "services" / "online_content" / "content.json"


def _seed(path: Path) -> bytes:
    """PKCS8 PEM（Ed25519 恒为 48 字节、末 32 字节是种子）或 32 字节种子的 base64 / hex。"""
    text = path.read_text("ascii").strip()
    if "BEGIN PRIVATE KEY" in text:
        der = base64.b64decode("".join(x for x in text.splitlines() if "-----" not in x))
        if len(der) != 48 or der[:16] != bytes.fromhex("302e020100300506032b657004220420"):
            raise SystemExit("不是 Ed25519 PKCS8 私钥")
        return der[16:]
    raw = bytes.fromhex(text) if len(text) == 64 else base64.b64decode(text, validate=True)
    if len(raw) != 32:
        raise SystemExit("私钥长度不对")
    return raw


def sign(doc: dict, seed: bytes, key_id: str) -> bytes:
    from nacl.signing import SigningKey

    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = SigningKey(seed).sign(payload).signature
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return json.dumps(
        {"alg": "ed25519", "key_id": key_id, "payload": b64(payload), "sig": b64(sig)}
    ).encode()


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    from tavotto.engine import onlinecontent as oc
    from tavotto.engine.journalremote import RemoteCatalogError

    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    s = sub.add_parser("sign")
    s.add_argument("--key", type=Path, required=True)
    s.add_argument("--key-id", required=True)
    s.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    doc = json.loads(SOURCE.read_text("utf-8"))
    try:
        oc.check(doc)
        if a.cmd == "sign":
            raw = sign(doc, _seed(a.key), a.key_id)
            oc.parse(raw)
            if len(raw) > oc.MAX_BYTES:
                raise SystemExit("超过应用接受的体积上限")
            a.out.write_bytes(raw)
    except RemoteCatalogError as exc:
        print(f"不合格：{exc.code} {exc}", file=sys.stderr)
        return 1
    print(f"rev {doc['rev']}，{len(doc['pro_list'])} 项，合格")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
