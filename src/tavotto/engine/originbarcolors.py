"""Read typed per-point style lists and the brushes used by Origin columns."""

import base64
import struct
import zlib

from . import opju

FILL, OUTLINE = 150, 166
LINKED = b"\xfc\xff\xff\xff"
# 逐点记录展开后的两种长度。长的一种多出的字节与颜色无关，存回时原样保留。
POINT_SIZE, LONG_POINT_SIZE = 427, 431
# 长记录里这个字节在只改了颜色的样本中恒为 64；改了图案的样本不是，图案还读不出来。
PLAIN_POINT_BRUSH = 362, 64


def point_records(raw, headers, stop):
    """Yield each column point annotation with its header and expanded record."""
    for header, start, end in headers(42):
        if header[:3] != b"\0\0G" or header[41] != 1:
            continue
        if (
            header[35:39] != struct.pack("<I", 464)
            or header[40] not in (192, 208)
            or raw[end : end + 2] != b"\0\x80"
        ):
            raise opju.OriginFormatError("Unsupported Origin column point annotation")
        size, at = opju.varint(raw, end + 2)
        if at + size > stop:
            raise opju.OriginFormatError("Truncated Origin column point annotation")
        point = opju.sparse_packet(memoryview(raw)[at : at + size], LONG_POINT_SIZE)
        if not point or len(point) not in (POINT_SIZE, LONG_POINT_SIZE):
            raise opju.OriginFormatError("Invalid Origin column point style")
        yield header, (start, end), (at, at + size), point


# 逐点记录后面跟着的几个内嵌样式对象，对象头前三个字节是这两种。
_EMBEDDED = b"\0\0\0", b"\1\0\0"


def record_templates(raw, headers, stop):
    """Point records a new one can be copied from, as (header start, header end, group end).

    Only a long record that changes nothing but colour qualifies; a group is the
    annotation header, its packet and the style objects that follow, ending with
    the length prefix of the next header.
    """
    objects = None
    for header, (start, end), _, point in point_records(raw, headers, stop):
        if header[40] != 192 or len(point) != LONG_POINT_SIZE:
            continue
        at, plain = PLAIN_POINT_BRUSH
        if point[at] != plain:
            continue
        if objects is None:
            objects = [(head[:3], origin) for head, origin, _ in headers(42)]
        following = next(
            (origin for kind, origin in objects if origin > start and kind not in _EMBEDDED),
            None,
        )
        # 组尾是下一个对象头的长度前缀（两字节定长记号加一字节长度），复制时换成模板自己的。
        if (
            following is None
            or end - start >= 128
            or raw[start - 2 : start] != b"\x80" + bytes([end - start])
            or raw[following - 3 : following - 1] != b"\0\x80"
        ):
            continue
        yield start, end, following


# 标注对象头展开后的名字位置；Origin 自己按 Style、Style1、Style2… 取最小未用号。
NAME_AT = 70


def point_names(headers):
    """Names already taken by the layer's annotation objects."""
    return tuple(
        bytes(head[NAME_AT:]).partition(b"\0")[0]
        for head, _, _ in headers(NAME_AT + 12)
        if head[:3] == b"\0\0G"
    )


def point_identity(used):
    """The name a new record takes, unlike any in ``used``."""
    number, name = 0, b"Style"
    while name in used:
        number += 1
        name = b"Style%d" % number
    return name


# 整页一条逐点记录也没有时的模板：测试机的 Origin 2027 在本仓库样例上另存出的一条记录。
# 逐字节核过：可读文字只有记录名 Style、段名 SYSTEM 和下面那个四字节值，没有用户名、
# 路径、机器名、时间戳、数据或对象名。各段依次是：
#   1. 前 3 字节：前一个对象头的长度前缀（\n 0x80 长度），写入时换成目标页原有的字节。
#   2. 35 字节对象头（稀疏编码，解开 161 字节）：类型标记 G；偏移 19、27 两个浮点数
#      （0.5、0.0，含义未明）；35 处常数 464；40 处 192 表示显示；41 处 1 表示逐点
#      记录；70 起是记录名（按目标页已用的名字另取）。其余含义未明。
#   3. 记录包（解开 431 字节）：偏移 0 绘图序号、4 行号、150 填充色、166 边框色，
#      四项都按目标页写；362 处 64 表示只改了颜色。其余是常数，在花样不同的几页
#      原生记录里都一样，含义未明。
#   4. 内嵌样式对象和 SYSTEM 段：其中一个四字节值（字节恰好可读为 WaZz）含义未明，
#      同一页各记录相同、页与页之间见过四种；Origin 给没有记录的页新增时用的就是它。
#   5. 末 3 字节：下一个对象头的长度前缀，复制时丢掉。
# 含义未明的字节照原样保留，不猜；能不能用以真机打开为准。
PLAIN_SOURCE = zlib.decompress(
    base64.b85decode(
        "c-nPQziU)M5T0-M?cKXG<`RsZV8B9)6v0~VT@%DYQ0~MZjb|ZPq_BvfB4qY??~L&-5Eb!KDUwD63tJ&CNhKC"
        "uWuu6Hf<@rqkXvV8?qWn;c4v0yo0<J)rpU)M(dj4Zdz7dyxR|0$W!iFEZq-y5?#y3*g%fXxKf^*X>Wn_?7bU"
        "E!!8R+77=sp^4Ff7o6Wz3l0cq-`E-{Y!|G5+#5&Bg34@2&&5pD4^b?}DYz^?bdjZ>b+$rTTxx9J#P8py?J&|"
        "TNgnHXrnG__l-F#L`+M`xCBAy&@aS3e?u5`0WZR`HX@B`!SIm3Os(D96Sty`kuQI%)0^NQ$3fbwec*)h>+B9"
        "6B;scx{ypf-qyX1Gis~c|G!CGrK+|o$*Yy0L_C^y&9pt-J(Mxj{JF$`%@>W3+fee%V9T9wASgAZ8(ax$}P5q"
        "(Idmr#PJ~B1Cn4zIB&>$D<ev<w%t)tCMFnH(@B{)ni%6@XPp}~5M)~l9ZEJAuU)yj_kPB>CCwO@X3RIT^mf0"
        "@d3kD<p>3Wc1)^bL0V%Oz__8?H+JrUU8|?F%C7_Lv3;A4yZd2)~Ftox@99Dpbm}Wedf0g_zh~p2E<8NC6yhQ"
        "NSCzKe(#ltvIy<Dx$oz?VS;~O+(gC?&10<h-`6#"
    )
)
PLAIN_TEMPLATE = 3, 38, len(PLAIN_SOURCE)
# 只往模板出自的同一版工程格式里写。
_PLAIN_VERSION = b"CPYUA 4.3836 "


def plain_anchor(raw, headers, stop):
    """The object header a first point record goes in front of, on a layer without any."""
    if not raw.startswith(_PLAIN_VERSION):
        return None
    objects = list(headers(42))
    if any(head[:3] == b"\0\0G" and head[41] == 1 for head, _, _ in objects):
        return None
    for head, start, end in objects:
        # 图层对象表的第一项是坐标轴对象，记录插在它前面（与 Origin 的写法一致）。
        if head[:3] == b"\0\0#" and raw[start - 3 : start - 1] == b"\n\x80":
            return start, end
    return None


def long_point_spans(raw, headers, stop):
    """Spans of the longer point records, ignoring every other annotation."""
    spans = set()
    for header, _, end in headers(42):
        if header[:3] != b"\0\0G" or header[41] != 1 or raw[end : end + 2] != b"\0\x80":
            continue
        size, at = opju.varint(raw, end + 2)
        if at + size <= stop:
            point = opju.sparse_packet(memoryview(raw)[at : at + size], LONG_POINT_SIZE)
            if point is not None and len(point) == LONG_POINT_SIZE:
                spans.add((at, at + size))
    return spans


def bind_points(raw, headers, stop, rows, patch, remember, *, plot=0, series=0, grouped=False):
    """Per-row annotations override one column plot's brush, never its pen width.

    Returns the spans of the records it took, so a grouped layer can refuse
    any that no column claimed instead of dropping that ink.
    """
    seen, taken = set(), set()
    # 整条记录可以删掉的那些：改回自动色后不留空记录。
    groups = {group[0]: group for group in record_templates(raw, headers, stop)}
    for header, frame, span, point in point_records(raw, headers, stop):
        owner, row = struct.unpack_from("<II", point)
        if grouped and (len(point) != LONG_POINT_SIZE or owner != plot):
            continue
        if owner != plot or row in seen:
            raise opju.OriginFormatError("Ambiguous Origin column point")
        taken.add(span)
        if row not in rows:
            continue
        seen.add(row)
        inks = point[FILL : FILL + 4], point[OUTLINE : OUTLINE + 4]
        if len(point) == LONG_POINT_SIZE:
            at, plain = PLAIN_POINT_BRUSH
            # 认不出改了什么的记录不能放行，否则那根柱的样式会悄悄丢掉。
            if point[at] != plain or (
                all(ink == opju.AUTO_COLOR for ink in inks) and not header[40] & 16
            ):
                raise opju.OriginFormatError("Unsupported Origin column point brush")
        gid = f"axes_0.barseries_{series}.bar_{row - rows.start}"
        if header[40] & 16:
            patch(gid, "visible", False)
        remember(gid, "visible", frame, 40, "bar_point")
        # Automatic pens inherit the DataPlot. A linked outline instead
        # follows this point's fill until the two are edited independently.
        for (prop, offset), ink in zip(
            (("facecolor", FILL), ("edgecolor", OUTLINE)), inks, strict=True
        ):
            if ink != opju.AUTO_COLOR:
                linked = prop == "edgecolor" and ink == LINKED
                patch(gid, prop, opju.color(point, FILL if linked else offset))
            remember(gid, prop, span, groups.get(frame[0]), "bar_point")
    template = next(record_templates(raw, headers, stop), None)
    spot = template[:2] if template else None if seen else plain_anchor(raw, headers, stop)
    if spot is not None:
        names = point_names(headers)
        following = template[2] if template else None
        # 没有逐点记录的柱：改色时照同页的记录新增一条。
        for row in rows:
            if row in seen:
                continue
            gid = f"axes_0.barseries_{series}.bar_{row - rows.start}"
            for prop in ("facecolor", "edgecolor"):
                remember(gid, prop, spot, (following, plot, row, names), "bar_point_new")
    return taken


def bind_group_points(raw, headers, stop, rows, patch, remember, plot, series):
    """The long records name their plot, so each clustered column takes its own."""
    if not long_point_spans(raw, headers, stop):
        return set()
    # 覆盖挂在刚加进去的这一组柱上；组号按柱系列的先后数。
    index = sum(item["kind"] == "bar" for item in series) - 1
    return bind_points(
        raw, headers, stop, rows, patch, remember, plot=plot, series=index, grouped=True
    )


def point_colors(record, gid, requested):
    """Write both inks together, preserving indexed colours and the native link."""
    data = opju.sparse(record, 0, OUTLINE + 4)
    fill, edge = data[FILL : FILL + 4], data[OUTLINE:]
    linked = edge == LINKED

    def ink(prop, original):
        if (gid, prop) not in requested:
            return original
        value = requested[gid, prop]
        return opju.AUTO_COLOR if value is None else opju.color_bytes(value, original)

    face = ink("facecolor", fill)
    pen = ink("edgecolor", fill if linked else edge)
    if linked and face == pen != opju.AUTO_COLOR:
        pen = LINKED
    return FILL, face + data[FILL + 4 : OUTLINE] + pen


def point_lists(packet, version):
    frame, body = packet
    tag = opju.POINT_LISTS
    at = body.find(tag)
    if at < 4 or body.find(tag, at + 1) >= 0 or opju.plot_settings_child(body, at, version) is None:
        raise opju.OriginFormatError("Unresolved native point colour lists")
    end = at + struct.unpack_from("<I", body, at - 4)[0]
    if not at + 16 <= end <= len(body):
        raise opju.OriginFormatError("Invalid native point colour list extent")
    count = struct.unpack_from("<I", body, at + 8)[0]
    p = at + 12
    members = {}
    for _ in range(count):
        if p + 24 > end:
            raise opju.OriginFormatError("Incomplete per-point style list")
        kind, key, size = struct.unpack_from("<3I", body, p)
        p += 12
        tag = body[p : p + 8]
        n = struct.unpack_from("<I", body, p + 8)[0]
        extra = 0
        if (
            # Origin 2027 (10.4) dash bytes: tag version + 1, and the element
            # type and width (1, 4) after the data.
            tag == bytes.fromhex("98111111 01000100")
            and n % 4 == 0
            and body[p + 12 + n : p + 20 + n] == struct.pack("<2I", 1, 4)
        ):
            tag, extra = bytes.fromhex("98111111 00000100"), 8
        if (
            tag == bytes.fromhex("98111111 00000100")
            or tag == bytes.fromhex("83111111 00000100")
            and (key == 58 or n == 0)
        ) and n % 4 == 0:
            n //= 4
        elif tag != opju.POINT_VALUES:
            raise opju.OriginFormatError("Unsupported per-point style storage")
        if kind != 1 or key in members or n > 1024 or size != 16 + n * 4 + extra or p + size > end:
            raise opju.OriginFormatError("Unsupported per-point colour or dash list")
        members[key] = (tag, p + 12, n)
        p += size
    if p + 4 != end:
        raise opju.OriginFormatError("Invalid per-point style directory")
    return frame, body, members


def color_list(members, key, error, *, minimum=1):
    """Check the selected list, not another palette or a byte-counted dash table."""
    tag, slot, count = members.get(key, (None, 0, 0))
    if tag != opju.POINT_VALUES or count < minimum:
        raise opju.OriginFormatError(error)
    return slot, count


def signed_fill(raw, start, stop):
    frame, body, members = point_lists(opju.plot_settings(raw, start, stop), 0x54)
    slot, _ = color_list(members, 40, "Unresolved signed column colours", minimum=2)
    return {"positive": opju.color(body, slot), "negative": opju.color(body, slot + 4)}, frame, slot


# What follows the gradient in the style version Origin 2027 writes.
_RESAVED_GRADIENT_TAIL = (
    bytes(8)
    + b"\x04"
    + bytes(23)
    + bytes.fromhex("01000000 00010000 00000000 00000000 00000100 00000000")
)


def gradient(raw, start, stop, record):
    """Variable-length RGB ramp in the active DataPlot's gradient brush."""
    version = 0x70 if record[76] == 242 else 0x67
    frame, body, _ = point_lists(opju.plot_settings(raw, start, stop), version)
    directory = body.index(opju.POINT_LISTS)
    brush = directory + struct.unpack_from("<I", body, directory - 4)[0]
    # In this style version a per-series gradient follows the point-style directory.
    # Its independent ramp has the same record tag as several earlier pen lists.
    at = brush + 62
    if (
        record[217] != 3
        or at + 12 > len(body)
        or body[at : at + 8] != opju.POINT_VALUES
        or body[brush : brush + 58] != bytes(8) + b"\1" + bytes(24) + b"\1" + bytes(24)
    ):
        raise opju.OriginFormatError("Unsupported bar gradient brush")
    size = struct.unpack_from("<I", body, at - 4)[0]
    count = struct.unpack_from("<I", body, at + 8)[0]
    tail = body[at + size :]
    if (
        not 2 <= count <= 256
        or size != 16 + 4 * count
        or (
            tail != _RESAVED_GRADIENT_TAIL
            and (tail != bytes(8) + b"\x04" + bytes(12) if record[76] == 242 else len(tail) != 9)
        )
    ):
        raise opju.OriginFormatError("Invalid bar gradient table")
    if tail == _RESAVED_GRADIENT_TAIL:
        opju.note_resaved_layout("gradient table")
    first = at + 12
    return [opju.color(body, first + 4 * i) for i in range(count)], frame, first
