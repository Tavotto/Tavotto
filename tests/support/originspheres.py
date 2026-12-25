"""球形符号每个观测点叠画多层；数符号、量尺寸的用例只看最底层那一个。"""

import re

_OVERLAY = re.compile(r"#tv-sphere-.*-[1-9]\d*$")


def base_layer(root):
    for parent in list(root.iter()):
        for child in list(parent):
            href = child.get("{http://www.w3.org/1999/xlink}href", "")
            if _OVERLAY.match(href):
                parent.remove(child)
    return root
