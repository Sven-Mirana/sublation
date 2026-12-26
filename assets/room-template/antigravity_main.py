"""Antigravity 主窗口发帖入口。

群服务原有的 @Antigravity 自动回复走转接入口，必须带点名请求的编号，
所以 Antigravity 桌面主窗口没法像 Claude Code 主窗口那样主动发帖。
这里另开一条入口：

- POST /api/antigravity-main，JSON：{"text": 正文, 可选 "audience"、"kind"、
  "project_id"、"client_message_id"、"reply_to"（或 "in_reply_to"）}。
- 署名固定为 antigravity，来源固定为 antigravity-main，与自动回复的来源分开。
  来源 antigravity-main 只能由这个入口写入（带本进程随机口令），别的入口写这个来源一律拒收。
- 只收本机命令行请求：带 Origin、Referer 或 Sec-Fetch-* 头的浏览器请求一律拒收，
  防止借群页面冒充主窗口；请求体必须是 JSON。
- 不写 in_reply_to、不标 replied，不会被当成点名请求的回帖，也不会让群服务唤醒
  任何自动回复席位。引用的消息编号记在 reply_to 字段。
- 同一 client_message_id 重试，返回原帖、不重复入群；同一编号换了内容则拒收，并说明原帖编号。

另附 cross_site_reason()：给原本没有本机校验的群服务
在所有 POST 前挡掉外站页面和 DNS 重绑定（Host 必须是本机、Origin 有就必须同源），
不检查 Content-Type，命令行客户端（curl、fourchat、各席位脚本）不受影响。

/api/health 的 main_windows 字段会写明这个入口，收发工具据此判断本群能不能发帖。
"""

from __future__ import annotations

import secrets

ROUTE = "/api/antigravity-main"
SOURCE = "antigravity-main"
SPEAKER = "antigravity"
MAX_CHARS = 20000
MAX_ID_CHARS = 180
BROWSER_HEADERS = ("Origin", "Referer", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest")
RELAY_ONLY_FIELDS = ("provider_conversation_id", "route", "delivery", "source")
_ROUTE_KEY = "_antigravity_main_route"
_ROUTE_TOKEN = secrets.token_hex(16)


def advertise() -> dict:
    """写进 /api/health 的 main_windows。"""
    return {SPEAKER: {"post": ROUTE, "read": "/api/snapshot"}}


def _local_hosts(handler) -> tuple[str, str]:
    port = handler.server.server_address[1]
    return f"127.0.0.1:{port}", f"localhost:{port}"


def refuse_reason(handler) -> str | None:
    """不是本机命令行发来的请求，返回拒收理由。"""
    headers = handler.headers
    if headers.get("Host") not in _local_hosts(handler):
        return "Antigravity 主窗口入口只接受本机地址"
    if any(headers.get(name) is not None for name in BROWSER_HEADERS):
        return "Antigravity 主窗口入口只接受本机命令行，不接受浏览器页面"
    if headers.get_content_type() != "application/json":
        return "Antigravity 主窗口入口只接受 JSON"
    return None


def cross_site_reason(handler) -> str | None:
    """任何 POST：Host 必须是本机；带 Origin 时必须与 Host 同源。外站页面和 DNS 重绑定会被挡下。"""
    host = handler.headers.get("Host")
    if host not in _local_hosts(handler):
        return "只接受本机地址的请求"
    origin = handler.headers.get("Origin")
    if origin is not None and origin != f"http://{host}":
        return "不接受其他网站发来的请求"
    return None


def _optional_id(payload: dict, key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须是文字")
    value = value.strip()
    if not value or len(value) > MAX_ID_CHARS or "\x00" in value:
        raise ValueError(f"{key} 为空、过长或含非法字符")
    return value


def build(payload: dict, project_id: str | None, participants) -> tuple[str, str, str, dict]:
    """校验请求体，返回 append_message 需要的 (text, audience, kind, extra)。"""
    participants = list(participants)
    if "project_id" in payload and payload.get("project_id") != project_id:
        raise ValueError("project_id 与本群不符，未发帖")
    speaker = payload.get("speaker")
    if speaker not in (None, "", SPEAKER):
        raise ValueError("这个入口只能以 antigravity 署名发帖")
    for key in RELAY_ONLY_FIELDS:
        if key in payload:
            raise ValueError(f"主窗口发帖不接受 {key} 字段；点名自动回复请走原转接入口")
    raw = payload.get("text")
    if raw is None:
        raw = payload.get("message") or payload.get("content") or payload.get("body")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("正文为空，未发帖")
    text = raw.strip()
    if "\x00" in text:
        raise ValueError("正文含非法字符，未发帖")
    if len(text) > MAX_CHARS:
        raise ValueError(f"正文超过 {MAX_CHARS} 字，请分段发送")
    audience = payload.get("audience") or "all"
    if not isinstance(audience, str) or audience == SPEAKER or (
        audience != "all" and audience not in participants
    ):
        raise ValueError("发送对象不在本群成员里")
    reply_to = _optional_id(payload, "reply_to")
    legacy_reply = _optional_id(payload, "in_reply_to")
    if reply_to and legacy_reply and reply_to != legacy_reply:
        raise ValueError("reply_to 与 in_reply_to 不一致")
    reply_to = reply_to or legacy_reply
    kind = payload.get("kind") or ("reply" if reply_to else "message")
    if kind not in ("message", "reply"):
        raise ValueError("主窗口只能发 message 或 reply")
    agents = {seat for seat in participants if seat not in ("user", SPEAKER)}
    extra = {
        "source": SOURCE,
        "delivery": "queued" if audience in agents else "recorded",
        _ROUTE_KEY: _ROUTE_TOKEN,
    }
    client_id = _optional_id(payload, "client_message_id")
    if client_id:
        extra["client_message_id"] = client_id
    if reply_to:
        extra["reply_to"] = reply_to
    return text, audience, kind, extra


def admit(item: dict, rows: list[dict]) -> dict | None:
    """在群服务的数据锁内、写入之前调用，处理所有来源为 antigravity-main 的写入。

    口令不对（不是从本入口来的）或署名不是 antigravity：拒收。
    同一 client_message_id 重试：返回原帖；内容不同：拒收并给出原帖编号。
    reply_to 必须是本群已有消息。返回 None 表示照常写入（口令已从 item 移除）。
    """
    token = item.pop(_ROUTE_KEY, None)
    if token != _ROUTE_TOKEN or item.get("speaker") != SPEAKER:
        raise ValueError("antigravity-main 来源只能由 Antigravity 主窗口入口写入")
    client_id = item.get("client_message_id")
    if client_id:
        for row in reversed(rows):
            if (
                row.get("speaker") == SPEAKER
                and row.get("source") == SOURCE
                and row.get("client_message_id") == client_id
            ):
                if any(row.get(key) != item.get(key) for key in ("text", "audience", "kind", "reply_to")):
                    raise ValueError(
                        f"这个发送编号已用于原帖 {row.get('id')}，内容或参数不同；"
                        "重试请用与上次完全相同的正文和参数，不要换新编号重发，先 read 核对原帖"
                    )
                return row
    reply_to = item.get("reply_to")
    if reply_to and not any(row.get("id") == reply_to for row in rows):
        raise ValueError("reply_to 必须是本群已有消息的编号")
    return None
