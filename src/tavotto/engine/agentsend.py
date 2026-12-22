"""宿主插件 `tavotto_feedback` 的冻结与发送（ADR 0248 第 11 期）。

两步，中间隔着一次**由 MCP 服务端发起**的确认框：

1. `prepare_*`：零网络。脱敏、清掉看不见的字符，冻成一个 `Outbound`；框里的内容全部取自它。
2. `send`：只接收那个对象。调用方（MCP 服务端）只在用户本人确认后调它；工具参数到不了这里。

发送本身仍是应用里那两条链路（`contactsend` / `diagsend`），这里不碰网络。
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from . import brand, contactinbox, contactsend, diagnostictext, diagreport, diagsend, telemetry

#: 插件里发的文字上限：要在确认框里整段展示，所以比应用的「联系作者」短
BODY_MAX = 2000
SUBJECT_MAX = contactsend.SUBJECT_MAX
#: 等发送结果的上限；到点还没结束就如实回 `sending`，发送线程自己跑完
WAIT_S = 90.0
_POLL_S = 0.2
_sleep = time.sleep

#: 插件备的诊断包在 `diagsend` 里的会话键
_SCOPE = "agent-feedback"
#: 严格导出包里允许出现的条目与框里对它的说法。**名单之外的一律不发**（发送包独有的 `detail-*` /
#: `optional-*`、前端状态、任何附件都不在内）。
STRICT_ENTRIES = {
    "report.json": "版本、系统、渲染环境、项目状态与最近错误",
    "app.log": "程序日志（只有固定文字与错误类别）",
    "config.json": "Tavotto 的设置",
    "task-diagnostics.json": "最近任务的结果分类",
    "exec-traces.json": "最近任务的执行步骤与结果",
    "manifest.json": "包内清单",
    "README.txt": "包的说明",
}

#: 控制符（换行、制表除外）、零宽与双向覆盖：它们能让框里看到的和实际发出的不是一回事
_INVISIBLE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2069\ufeff]"
)


#: 框里的问题类别名：与应用「发送问题反馈」对话框同一套（`web/…/zh-CN/dialogs.json`，用例对拍）
CATEGORY_LABELS = {
    "render_failure": "渲染失败",
    "export_failure": "导出失败",
    "environment": "环境或依赖",
    "editing": "编辑出错",
    "install_update": "安装或更新",
    "performance": "卡顿或太慢",
    "crash": "闪退",
    "other": "其他",
}


class SendRefused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Outbound:
    """一份待确认的外发内容。冻结后不再改：改一个字就得重新 `prepare_*`、重新弹框。"""

    kind: str  # message | diagnostics
    #: 要发的文字（已脱敏），框里原样展示；诊断包 = 附言
    text: str
    subject: str = ""
    reply_email: str = ""
    locale: str = "en-US"
    # ---- 诊断包 ----
    category: str = ""
    path: str = ""
    entries: tuple[tuple[str, int], ...] = ()
    size: int = 0
    sha256: str = ""
    #: `diagsend` 里持有这份字节的会话
    session: str = ""
    gen: int = 0


def clean_text(value: object, limit: int, code: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SendRefused("text_invalid")
    text = _INVISIBLE.sub("", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(text) > limit:
        raise SendRefused(code)
    # 先限长再脱敏：脱敏只会把密钥、主目录、邮箱换短或换成占位符
    return diagnostictext.redact_text(text)


def prepare_message(body: object, subject: object = None, reply_email: object = None) -> Outbound:
    if not contactsend.enabled():
        raise SendRefused("send_disabled")
    text = clean_text(body, BODY_MAX, "body_too_long")
    if not text:
        raise SendRefused("body_required")
    title = " ".join(clean_text(subject, SUBJECT_MAX, "subject_too_long").split())
    email = ""
    if reply_email not in (None, ""):
        # 回信地址是用户要作者看到的东西：不脱敏，但必须像个地址，并在框里单列
        email = _INVISIBLE.sub("", str(reply_email)).strip()
        if not contactsend.valid_email(email):
            raise SendRefused("email_invalid")
    locale = "zh-CN" if re.search("[\u4e00-\u9fff]", title + text) else "en-US"
    return Outbound("message", text, subject=title[:SUBJECT_MAX], reply_email=email, locale=locale)


def prepare_diagnostics(
    root: str | None, project_id, *, category: object = None, note: object = None
) -> tuple[Outbound, str]:
    """建一份**严格脱敏**的包（同时存本机），冻住它的字节。回 `(Outbound, 不能发的原因或空串)`。"""
    cat = diagsend.DEFAULT_CATEGORY if category in (None, "") else category
    if cat not in diagsend.CATEGORIES:
        raise SendRefused("category_invalid")
    text = clean_text(note, diagsend.NOTE_MAX_CHARS, "note_too_long")
    made = diagreport.export_bundle(root, project_id)
    out = Outbound(
        "diagnostics",
        text,
        category=cat,
        path=made["path"],
        entries=tuple((e["name"], e["bytes"]) for e in made["entries"]),
        size=made["size"],
        sha256=made["sha256"],
    )
    if any(name not in STRICT_ENTRIES for name, _ in out.entries):
        return out, "not_strict"
    data = Path(out.path).read_bytes()
    if hashlib.sha256(data).hexdigest() != out.sha256:
        return out, "bundle_changed"
    try:
        held = diagsend.prepare(data, scope=_SCOPE)
    except diagsend.SendError as exc:
        return out, "disabled" if exc.code == "send_disabled" else exc.code
    if held["too_large"]:
        return out, "too_large"
    return replace(out, session=held["id"], gen=held["gen"]), ""


def _environment(locale: str) -> str:
    return "、".join(
        (
            f"版本 {contactsend._version()}",
            f"系统 {telemetry._platform()}",
            f"架构 {telemetry._arch()}",
            f"安装方式 {contactsend.contact_distribution(telemetry._distribution())}",
            f"语言 {locale}",
        )
    )


def confirmation_text(out: Outbound) -> str:
    """确认框正文。要发的文字放在最后：它后面不再有别的行，正文里仿写的「收件方」也冒充不了上面那几行。"""
    if out.kind == "diagnostics":
        return _bundle_confirmation_text(out)
    hosts = " / ".join(t.host for t in contactsend.resolve_targets(out.locale))
    reply = f"发到 {out.reply_email}，并显示在" if out.reply_email else "显示在"
    lines = [
        f"{brand.PRODUCT_NAME} 请求把下面这条反馈发给作者。只有您勾选并确认才会发送。",
        "",
        f"收件方：{brand.PRODUCT_NAME} 作者（{brand.FEEDBACK_EMAIL}），经 {hosts}",
        f"保存多久：来信与回复在服务器上保存 {contactinbox.RETENTION_DAYS} 天",
        f"随信发送：{_environment(out.locale)}；没有附件",
        f"作者的回复：{reply} {brand.PRODUCT_NAME} 应用的「我的来信」",
        f"主题：{out.subject or '（无）'}",
        f"正文（{len(out.text)} 字，从下一行到结尾原样发送）：",
        out.text,
    ]
    return "\n".join(lines)


def _bundle_confirmation_text(out: Outbound) -> str:
    target = diagsend.resolve_target()
    host = target.host if target else ""
    lines = [
        f"{brand.PRODUCT_NAME} 请求把一份诊断包发给作者。只有您勾选并确认才会发送。",
        "",
        f"收件方：{brand.PRODUCT_NAME} 的诊断接收服务（{host}），包存放在腾讯云 COS（中国大陆）",
        f"保存多久：{diagsend.RETENTION_DAYS} 天后删除",
        "脱敏：严格脱敏（与「导出诊断包」相同）。不含图、脚本源码、数据文件、脚本打印的内容，也没有附件",
        f"随包发送：版本 {diagsend._version()}、系统 {telemetry._platform()}、架构 {telemetry._arch()}、"
        f"安装方式 {telemetry._distribution()}、类别 {CATEGORY_LABELS[out.category]}；作者无法从这里回复您",
        f"本机副本：{out.path}",
        f"大小：{out.size} 字节；sha256 {out.sha256}",
        "包内条目：",
        *(f"- {name}（{size} 字节）：{STRICT_ENTRIES[name]}" for name, size in out.entries),
    ]
    if out.text:
        lines += [f"附言（{len(out.text)} 字，从下一行到结尾原样发送）：", out.text]
    else:
        lines.append("附言：（无）")
    return "\n".join(lines)


def send(out: Outbound) -> dict:
    """**用户刚在确认框里同意了 `out`**。回 `{state: sent|failed|sending|unknown, id?, code?}`。"""
    if out.kind == "diagnostics":
        return _send_bundle(out)
    meta = {
        "subject": out.subject,
        "body": out.text,
        "reply_email": out.reply_email,
        "locale": out.locale,
    }
    try:
        started = contactsend.start(meta, [])
    except contactsend.ContactError as exc:
        return {"state": "failed", "code": exc.code}
    final = _wait(contactsend.status, started)
    result: dict = {"state": final["state"]}
    if final.get("message_id"):
        result["id"] = final["message_id"]
    if final["state"] == "failed":
        result["code"] = final.get("code")
    return result


def _file_digest(path: str) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def _send_bundle(out: Outbound) -> dict:
    # 发的是本机那份文件的字节：框开着时它被改过、删掉了，就不发（重新调一次会重建、重新弹框）
    if _file_digest(out.path) != out.sha256:
        return {"state": "failed", "code": "bundle_changed"}
    try:
        started = diagsend.start(
            out.session,
            confirmed=True,
            category=out.category,
            note=out.text,
            gen=out.gen,
            scope=_SCOPE,
            reply=False,
            summary=False,
        )
        final = _wait(lambda: diagsend.status(out.session, scope=_SCOPE), started)
    except diagsend.SendError as exc:
        return {"state": "failed", "code": exc.code}
    result: dict = {"state": final["state"]}
    if final.get("report_id"):
        result["id"] = final["report_id"]
    if final["state"] == "failed":
        result["code"] = final.get("code")
    return result


def _wait(status, first: dict) -> dict:
    deadline = time.monotonic() + WAIT_S
    cur = first
    while cur["state"] in ("sending", "cancelling") and time.monotonic() < deadline:
        _sleep(_POLL_S)
        cur = status()
    cur = dict(cur)
    cur["state"] = {"done": "sent", "cancelling": "sending"}.get(cur["state"], cur["state"])
    return cur
