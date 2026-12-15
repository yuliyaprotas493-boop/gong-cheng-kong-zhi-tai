#!/usr/bin/env python3
"""飞书官方 SDK 长连接桥（准备层，未绑定不假装通）。

借力：飞书官方 Python SDK `lark-oapi`（MIT），长连接（WebSocket）接收事件，
不需要公网回调地址/域名/内网穿透；本机只要能访问公网即可主动连出去。
仅企业自建应用支持长连接模式；同一应用多客户端时事件只随机投递给其中一个
（集群模式），处理须在 3 秒内完成，慢活先入队再异步做。

凭证只走环境变量 / 安全通道注入，绝不写进代码、文件或日志：
    FEISHU_APP_ID           应用 App ID（cli_ 开头）
    FEISHU_APP_SECRET       应用 App Secret
    FEISHU_RECEIVE_ID       默认接收人 open_id（或 chat_id，配合下面一项）
    FEISHU_RECEIVE_ID_TYPE  open_id（默认）/ chat_id / union_id / user_id / email
    FEISHU_DOMAIN           默认 https://open.feishu.cn（中国版）

装 SDK（绑定时执行一次）：pip install -U lark-oapi
未装 SDK / 未填凭证时，本模块仍可离线构造消息、查状态、看绑定步骤，
但 send / 长连接会明确返回「待绑/待装」，不会假装已通。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from typing import Any, Callable, Optional

try:  # 官方 SDK 可选依赖：没装也能离线构造/测试
    import lark_oapi as lark  # type: ignore
except Exception:  # noqa: BLE001
    lark = None  # type: ignore

ENV_KEYS = ("FEISHU_APP_ID", "FEISHU_APP_SECRET")
VALID_RECEIVE_ID_TYPES = ("open_id", "chat_id", "union_id", "user_id", "email")

BINDING_STEPS = [
    "1. 负责人扫码登录飞书开放平台（open.feishu.cn），创建一个「企业自建应用」"
    "（长连接只支持企业自建应用，商店应用不行）。",
    "2. 在应用里开启「机器人」能力；权限管理里开通 im:message（以应用身份发消息）"
    "和接收消息所需权限，按最小权限勾，不要全开。",
    "3. 事件订阅里选择「使用长连接接收事件」（不用填回调 URL、不用公网域名），"
    "订阅 im.message.receive_v1（接收消息 v2.0）。",
    "4. 创建版本并发布；如需管理员审批，只提交一次审批，等批完不要重复提交刷屏。",
    "5. 负责人在飞书里扫码/搜索把机器人加为好友（或拉进目标群），给机器人发一句话；"
    "长连接收到事件后即可从 sender 拿到负责人的 open_id（群聊则记 chat_id）。",
    "6. 在开放平台「凭证与基础信息」复制 App ID / App Secret，经安全通道填入"
    "环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET，并填 FEISHU_RECEIVE_ID（open_id）；"
    "密钥不进聊天、不进文件、不进仓库。",
    "7. 本机装官方 SDK：pip install -U lark-oapi（MIT）。",
    "8. 先跑 python3 feishu_bridge.py --status 确认状态为「就绪未连接」，"
    "再 --dry-run 预览一条通知，最后 --serve 起长连接并真发一条测试通知验收。",
]


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def credentials() -> dict[str, str]:
    return {
        "app_id": _env("FEISHU_APP_ID"),
        "app_secret": _env("FEISHU_APP_SECRET"),
        "receive_id": _env("FEISHU_RECEIVE_ID"),
        "receive_id_type": _env("FEISHU_RECEIVE_ID_TYPE") or "open_id",
        "domain": _env("FEISHU_DOMAIN") or "https://open.feishu.cn",
    }


def status() -> dict[str, Any]:
    """诚实状态：待绑 / 待装 SDK / 就绪未连接。永不自称已连接。"""
    cred = credentials()
    missing = [k for k in ENV_KEYS if not _env(k)]
    sdk_installed = lark is not None
    if missing:
        state, hint = "待绑", "缺凭证 " + ", ".join(missing) + "，等负责人扫码建应用后经安全通道填入"
    elif not sdk_installed:
        state, hint = "待装SDK", "凭证已填，执行 pip install -U lark-oapi"
    else:
        state, hint = "就绪未连接", "凭证与 SDK 齐了，--serve 起长连接后才算通"
    return {
        "channel": "feishu",
        "state": state,
        "connected": False,  # 只有长连接进程真连上并收到事件才由运行方改口径
        "sdk": "lark-oapi (MIT)",
        "sdk_installed": sdk_installed,
        "missing_env": missing,
        "receive_id_set": bool(cred["receive_id"]),
        "receive_id_type": cred["receive_id_type"],
        "domain": cred["domain"],
        "hint": hint,
    }


# ---------- 离线消息构造（无凭证可测） ----------

def build_text_message(text: str, receive_id: str = "",
                       receive_id_type: str = "open_id") -> dict[str, Any]:
    """构造 im.v1 create message 的请求体（content 是 JSON 字符串，官方格式）。"""
    if not str(text).strip():
        raise ValueError("text 不能为空")
    if receive_id_type not in VALID_RECEIVE_ID_TYPES:
        raise ValueError(f"receive_id_type 须为 {VALID_RECEIVE_ID_TYPES}")
    return {
        "receive_id_type": receive_id_type,
        "receive_id": receive_id or credentials()["receive_id"],
        "msg_type": "text",
        "content": json.dumps({"text": str(text)}, ensure_ascii=False),
        "uuid": uuid.uuid4().hex,  # 官方去重键（1 小时内同 uuid 只发一次）
    }


def build_card_message(title: str, body: str, receive_id: str = "",
                       receive_id_type: str = "open_id") -> dict[str, Any]:
    """构造交互卡片通知（单向通知用，无按钮回调依赖）。"""
    if receive_id_type not in VALID_RECEIVE_ID_TYPES:
        raise ValueError(f"receive_id_type 须为 {VALID_RECEIVE_ID_TYPES}")
    card = {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": str(title)[:100]},
                   "template": "blue"},
        "elements": [{"tag": "div",
                      "text": {"tag": "lark_md", "content": str(body)}}],
    }
    return {
        "receive_id_type": receive_id_type,
        "receive_id": receive_id or credentials()["receive_id"],
        "msg_type": "interactive",
        "content": json.dumps(card, ensure_ascii=False),
        "uuid": uuid.uuid4().hex,
    }


def parse_incoming_event(event: dict[str, Any]) -> dict[str, Any]:
    """离线解析 im.message.receive_v1 事件 dict（长连接回调与测试共用）。"""
    body = event.get("event", event) if isinstance(event, dict) else {}
    msg = body.get("message", {}) or {}
    sender = body.get("sender", {}) or {}
    sender_id = sender.get("sender_id", {}) or {}
    text = ""
    raw = (msg.get("body") or {}).get("content") or msg.get("content") or ""
    if raw:
        try:
            text = str(json.loads(raw).get("text", ""))
        except Exception:  # noqa: BLE001
            text = str(raw)
    return {
        "message_id": msg.get("message_id", ""),
        "chat_id": msg.get("chat_id", ""),
        "chat_type": msg.get("chat_type", ""),
        "msg_type": msg.get("message_type") or msg.get("msg_type", ""),
        "text": text,
        "sender_open_id": sender_id.get("open_id") or sender.get("id", ""),
        "sender_type": sender.get("sender_type", ""),
    }


# ---------- 单向通知发送 ----------

def send_notification(text: str, receive_id: str = "",
                      receive_id_type: str = "", dry_run: bool = False) -> dict[str, Any]:
    """单向通知。无凭证/无 SDK 明标待绑/待装，绝不假装已发。"""
    cred = credentials()
    payload = build_text_message(
        text, receive_id=receive_id,
        receive_id_type=receive_id_type or cred["receive_id_type"])
    if dry_run:
        return {"ok": True, "dry_run": True, "state": status()["state"], "payload": payload}
    st = status()
    if st["state"] != "就绪未连接":
        return {"ok": False, "sent": False, "state": st["state"], "hint": st["hint"]}
    if not payload["receive_id"]:
        return {"ok": False, "sent": False, "state": "待绑",
                "hint": "缺 FEISHU_RECEIVE_ID（负责人的 open_id 或目标 chat_id）"}
    client = (lark.Client.builder().app_id(cred["app_id"])
              .app_secret(cred["app_secret"]).domain(cred["domain"]).build())
    request = (lark.im.v1.CreateMessageRequest.builder()
               .receive_id_type(payload["receive_id_type"])
               .request_body(lark.im.v1.CreateMessageRequestBody.builder()
                             .receive_id(payload["receive_id"])
                             .msg_type(payload["msg_type"])
                             .content(payload["content"])
                             .uuid(payload["uuid"]).build())
               .build())
    resp = client.im.v1.message.create(request)
    ok = bool(getattr(resp, "success", lambda: False)())
    return {"ok": ok, "sent": ok, "state": "已发送" if ok else "发送失败",
            "code": getattr(resp, "code", None), "msg": getattr(resp, "msg", ""),
            "ts": int(time.time())}


# ---------- 长连接（绑定后启用） ----------

def build_event_handler(on_message: Optional[Callable[[dict[str, Any]], None]] = None):
    """官方长连接事件分发器；两个参数必须为空字符串（官方要求）。"""
    if lark is None:
        raise RuntimeError("待装SDK：pip install -U lark-oapi")

    def _on_p2(data) -> None:  # im.message.receive_v1，须 3 秒内返回
        try:
            raw = json.loads(lark.JSON.marshal(data))
        except Exception:  # noqa: BLE001
            raw = {}
        parsed = parse_incoming_event(raw)
        if on_message:
            on_message(parsed)
        else:
            print(json.dumps(parsed, ensure_ascii=False), flush=True)

    return (lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(_on_p2).build())


def start_long_connection(on_message: Optional[Callable[[dict[str, Any]], None]] = None) -> dict[str, Any]:
    """阻塞式长连接。未就绪时直接返回待绑/待装，不起假连接。"""
    st = status()
    if st["state"] != "就绪未连接":
        return {"ok": False, "connected": False, "state": st["state"], "hint": st["hint"]}
    cred = credentials()
    cli = lark.ws.Client(cred["app_id"], cred["app_secret"],
                         event_handler=build_event_handler(on_message),
                         log_level=lark.LogLevel.INFO, domain=cred["domain"])
    cli.start()  # 阻塞常驻，SDK 自带断线重连
    return {"ok": True, "connected": False, "state": "长连接已退出"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="飞书长连接桥（待绑不假装通）")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--binding-steps", action="store_true")
    ap.add_argument("--dry-run", metavar="TEXT")
    ap.add_argument("--send", metavar="TEXT")
    ap.add_argument("--serve", action="store_true", help="起长连接（阻塞）")
    args = ap.parse_args(argv)
    if args.binding_steps:
        print("\n".join(BINDING_STEPS))
    elif args.dry_run:
        print(json.dumps(send_notification(args.dry_run, dry_run=True),
                         ensure_ascii=False, indent=2))
    elif args.send:
        print(json.dumps(send_notification(args.send), ensure_ascii=False, indent=2))
    elif args.serve:
        print(json.dumps(start_long_connection(), ensure_ascii=False))
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
