"""取桌面壳启动页和救援页中实际执行的内联脚本。"""

from html.parser import HTMLParser


class _Scripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.scripts: list[str] = []
        self.parts: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and not any(name == "src" for name, _ in attrs):
            self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.parts is not None:
            self.scripts.append("".join(self.parts))
            self.parts = None


def inline_script(page: str) -> str:
    parser = _Scripts()
    parser.feed(page)
    parser.close()
    assert parser.parts is None, "内联脚本没有结束标签"
    assert len(parser.scripts) == 1, "页面必须恰有一个内联脚本"
    (script,) = parser.scripts
    assert script.strip(), "内联脚本为空"
    return script
