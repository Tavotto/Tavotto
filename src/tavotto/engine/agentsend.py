"""宿主插件 `tavotto_feedback` 的冻结与发送（ADR 0248 第 11 期）。

两步，中间隔着一次**由 MCP 服务端发起**的确认框：

1. `prepare_*`：零网络。脱敏、清掉看不见的字符，冻成一个 `Outbound`；框里的内容全部取自它。
2. `send`：只接收那个对象。调用方（MCP 服务端）只在用户本人确认后调它；工具参数到不了这里。

发送本身仍是应用里那两条链路（`contactsend` / `diagsend`），这里不碰网络。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from . import brand, contactinbox, contactsend, diagnostictext, telemetry

#: 插件里发的文字上限：要在确认框里整段展示，所以比应用的「联系作者」短
BODY_MAX = 2000
SUBJECT_MAX = contactsend.SUBJECT_MAX
#: 等发送结果的上限；到点还没结束就如实回 `sending`，发送线程自己跑完
WAIT_S = 90.0
_POLL_S = 0.2
_sleep = time.sleep

#: 控制符（换行、制表除外）、零宽与双向覆盖：它们能让框里看到的和实际发出的不是一回事
_INVISIBLE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2069\ufeff]"
)


class SendRefused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Outbound:
    """一份待确认的外发内容。冻结后不再改：改一个字就得重新 `prepare_*`、重新弹框。"""

    kind: str  # message
    #: 要发的文字（已脱敏），框里原样展示
    text: str
    subject: str = ""
    reply_email: str = ""
    locale: str = "en-US"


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
    hosts = " / ".join(t.host for t in contactsend.resolve_targets(out.locale))
    reply = f"发到 {out.reply_email}，并显示在" if out.reply_email else "显示在"
    lines = [
        f"{brand.PRODUCT_NAME} 请求把下面这条反馈发给作者。只有你勾选并确认才会发送。",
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


def send(out: Outbound) -> dict:
    """**用户刚在确认框里同意了 `out`**。回 `{state: sent|failed|sending, id?, code?}`。"""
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


def _wait(status, first: dict) -> dict:
    deadline = time.monotonic() + WAIT_S
    cur = first
    while cur["state"] in ("sending", "cancelling") and time.monotonic() < deadline:
        _sleep(_POLL_S)
        cur = status()
    cur = dict(cur)
    cur["state"] = {"done": "sent", "cancelling": "sending"}.get(cur["state"], cur["state"])
    return cur
