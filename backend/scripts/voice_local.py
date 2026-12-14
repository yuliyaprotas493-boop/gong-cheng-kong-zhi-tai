#!/usr/bin/env python3
"""本机免费语音: Piper TTS(中文 huayan) + Vosk STT(中文 small),全本地无外发。
实测 2026-12-14: piper 生成 3.29s wav; vosk 转回「控制台 语音 测试 有 三件 事 等 你 排版」
(原句「…等你拍板」,同音误字一处)。VM 无声卡(/dev/snd 不存在):只能生成/转写文件,
播放与录音在用户手机浏览器做(Web Speech,见 voice-notify-web.ts),或把 wav 发到聊天。
安装(免费,约 290MB): pip install --target $VOICE_HOME/piper piper-tts
  pip install --target $VOICE_HOME/vosk vosk
  模型: huggingface rhasspy/piper-voices zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx(+.json)
        alphacephei.com/vosk/models/voREDACTED.22.zip
环境变量: VOICE_HOME(默认 /tmp/d-voice-home;正式用放 ~/workspace/voice-home),
  PIPER_MODEL, VOSK_MODEL 覆盖模型路径。PYTHONPATH 需含 piper/vosk 的 --target 目录,
  本脚本自动把 $VOICE_HOME/{piper,vosk} 加进 sys.path。
用法: voice_local.py probe | tts "文本" out.wav | stt in.wav
"""
import argparse, json, os, shutil, subprocess, sys, wave
from pathlib import Path

HOME = Path(os.environ.get("VOICE_HOME", "/tmp/d-voice-home"))
for sub in ("piper", "vosk"):
    p = HOME / sub
    if p.exists():
        sys.path.insert(0, str(p))
# 探针期实测布局(/tmp/d-piper,/tmp/d-vosk)也认
for p in ("/tmp/d-piper", "/tmp/d-vosk"):
    if os.path.isdir(p):
        sys.path.insert(0, p)

def piper_model():
    for cand in (os.environ.get("PIPER_MODEL"), HOME / "zh_CN-huayan-medium.onnx",
                 "/tmp/zh_CN-huayan-medium.onnx"):
        if cand and os.path.exists(cand):
            return str(cand)
    return None

def vosk_model():
    for cand in (os.environ.get("VOSK_MODEL"), HOME / "voREDACTED.22",
                 "/tmp/voREDACTED.22"):
        if cand and os.path.isdir(cand):
            return str(cand)
    return None

def probe():
    out = {"soundCard": os.path.exists("/dev/snd"),
           "display": bool(os.environ.get("DISPLAY")),
           "dbus": bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")),
           "notifySend": shutil.which("notify-send"),
           "systemTts": [x for x in ("espeak", "espeak-ng", "festival", "flite", "spd-say")
                         if shutil.which(x)],
           "piperModel": piper_model(), "voskModel": vosk_model()}
    try:
        import piper  # noqa
        out["piperImport"] = True
    except Exception as e:
        out["piperImport"] = f"no: {e}"
    try:
        import vosk  # noqa
        out["voskImport"] = True
    except Exception as e:
        out["voskImport"] = f"no: {e}"
    return out

def tts(text, out_wav):
    model = piper_model()
    if not model:
        raise SystemExit("没找到 piper 中文模型,先按文件头装")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        [x for x in sys.path if x] + [os.environ.get("PYTHONPATH", "")]))
    r = subprocess.run([sys.executable, "-m", "piper", "-m", model, "-f", out_wav],
                       input=text.encode(), capture_output=True, timeout=120, env=env)
    if r.returncode != 0:
        raise SystemExit(f"piper 失败: {r.stderr.decode()[-500:]}")
    with wave.open(out_wav) as w:
        dur = w.getnframes() / w.getframerate()
    return {"wav": out_wav, "bytes": os.path.getsize(out_wav), "durationSec": round(dur, 2)}

def stt(in_wav):
    model = vosk_model()
    if not model:
        raise SystemExit("没找到 vosk 中文模型,先按文件头装")
    from vosk import Model, KaldiRecognizer, SetLogLevel
    SetLogLevel(-1)
    with wave.open(in_wav) as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise SystemExit("vosk 要单声道 16bit wav;先 ffmpeg -ac 1 -ar 16000 转")
        rec = KaldiRecognizer(Model(model), wf.getframerate())
        while True:
            d = wf.readframes(4000)
            if not d:
                break
            rec.AcceptWaveform(d)
    return json.loads(rec.FinalResult())

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    t = sub.add_parser("tts"); t.add_argument("text"); t.add_argument("out")
    s = sub.add_parser("stt"); s.add_argument("wav")
    a = ap.parse_args()
    print(json.dumps(probe() if a.cmd == "probe" else
                     tts(a.text, a.out) if a.cmd == "tts" else stt(a.wav),
                     ensure_ascii=False))
