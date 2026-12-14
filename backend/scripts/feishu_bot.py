#!/usr/bin/env python3
"""飞书机器人接线(等用户建应用授权后即通,现在无凭据=明标未绑,不假装)。
凭据只从环境变量读(由安全保管注入,不写文件/聊天): FEISHU_APP_ID, FEISHU_APP_SECRET,
FEISHU_CHAT_ID(群 oc_...), 可选 FEISHU_VERIFICATION_TOKEN / FEISHU_ENCRYPT_KEY(事件订阅)。
能力: check(查配置齐不齐,不发请求) / token(换 tenant_access_token) /
      send "文本"(发群消息) / parse-event <file>(解析事件回调: url_verification 挑战、
      im.message.receive_v1 提问提取,含 @机器人 文本清洗)。
入站服务: 控制台是 TS space,没有公网回调端点;长连接模式需常驻进程(飞书 SDK ws),
或回调打到一个公网小服务再转发进控制台 messageQueue。二选一见 D 报告。
"""
import argparse, hashlib, json, os, re, ssl, sys, urllib.request

BASE = "https://open.feishu.cn/open-apis"

def config():
    return {k: bool(os.environ.get(k)) for k in
            ("FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_CHAT_ID",
             "FEISHU_VERIFICATION_TOKEN", "FEISHU_ENCRYPT_KEY")}

def _post(path, payload, token=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    # 本机走代理: urllib 认环境代理;CA 用 SSL_CERT_FILE(代理自签链)
    ctx = ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or None)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ctx))
    with opener.open(req, timeout=20) as r:
        return json.loads(r.read())

def tenant_token():
    cfg = config()
    if not (cfg["FEISHU_APP_ID"] and cfg["FEISHU_APP_SECRET"]):
        raise SystemExit("未绑:缺 FEISHU_APP_ID/FEISHU_APP_SECRET(用户建应用后存安全保管注入)")
    d = _post("/auth/v3/tenant_access_token/internal",
              {"app_id": os.environ["FEISHU_APP_ID"],
               "app_secret": os.environ["FEISHU_APP_SECRET"]})
    if d.get("code") != 0:
        raise SystemExit(f"飞书换 token 失败 code={d.get('code')} msg={d.get('msg')}")
    return d["tenant_access_token"]

def send_text(text, chat_id=None):
    chat_id = chat_id or os.environ.get("FEISHU_CHAT_ID")
    if not chat_id:
        raise SystemExit("未绑:缺 FEISHU_CHAT_ID(机器人拉进群后取群 id)")
    d = _post("/im/v1/messages?receive_id_type=chat_id",
              {"receive_id": chat_id, "msg_type": "text",
               "content": json.dumps({"text": text}, ensure_ascii=False)},
              token=tenant_token())
    if d.get("code") != 0:
        raise SystemExit(f"飞书发消息失败 code={d.get('code')} msg={d.get('msg')}")
    return {"messageId": d["data"]["message_id"]}

def verify_signature(timestamp, nonce, body_bytes, encrypt_key):
    """事件回调签名: sha256(timestamp+nonce+encrypt_key+body) 与 header 对比由调用方做。"""
    return hashlib.sha256(timestamp.encode() + nonce.encode()
                          + encrypt_key.encode() + body_bytes).hexdigest()

def parse_event(payload):
    """纯解析(可测): 返回 {kind: challenge|question|other, ...}"""
    if payload.get("type") == "url_verification":
        return {"kind": "challenge", "challenge": payload.get("challenge", "")}
    header = payload.get("header", {})
    if header.get("event_type") == "im.message.receive_v1":
        ev = payload.get("event", {})
        msg = ev.get("message", {})
        try:
            text = json.loads(msg.get("content", "{}")).get("text", "")
        except Exception:
            text = ""
        text = re.sub(r"@_user_\d+\s*", "", text).strip()  # 去 @机器人 占位
        return {"kind": "question", "text": text, "chatId": msg.get("chat_id", ""),
                "messageId": msg.get("message_id", ""), "chatType": msg.get("chat_type", ""),
                "senderOpenId": ev.get("sender", {}).get("sender_id", {}).get("open_id", "")}
    return {"kind": "other", "eventType": header.get("event_type", payload.get("type", ""))}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    s = sub.add_parser("send"); s.add_argument("text")
    p = sub.add_parser("parse-event"); p.add_argument("file")
    a = ap.parse_args()
    if a.cmd == "check":
        cfg = config()
        print(json.dumps({"bound": cfg["FEISHU_APP_ID"] and cfg["FEISHU_APP_SECRET"]
                          and cfg["FEISHU_CHAT_ID"], "configPresent": cfg},
                         ensure_ascii=False))
    elif a.cmd == "send":
        print(json.dumps(send_text(a.text), ensure_ascii=False))
    else:
        print(json.dumps(parse_event(json.load(open(a.file))), ensure_ascii=False))
