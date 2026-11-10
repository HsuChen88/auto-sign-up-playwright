"""通知：桌面通知（notify-send）＋選用的手機推播（ntfy）。

手機推播需在 .env 或環境變數設定 NTFY_TOPIC（可選 NTFY_SERVER，預設 https://ntfy.sh）。
推播內容會經過 ntfy 伺服器，請勿放入帳號密碼等敏感資訊。
"""
import json
import os
import subprocess
import urllib.request
from enum import IntEnum
from pathlib import Path

ENV_FILE = Path(__file__).with_name(".env")
DEFAULT_NTFY_SERVER = "https://ntfy.sh"
REQUEST_TIMEOUT_SECONDS = 10


class Level(IntEnum):
    """數值即 ntfy 的 priority（3 一般、4 高、5 緊急）。"""

    INFO = 3
    WARN = 4
    URGENT = 5


def load_dotenv(path: Path = ENV_FILE):
    """讀取 .env（KEY=VALUE）；已存在的環境變數優先，不覆蓋。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _send_desktop(title: str, message: str, level: Level):
    urgency = "normal" if level == Level.INFO else "critical"
    subprocess.run(
        ["notify-send", "-u", urgency, title, message],
        timeout=REQUEST_TIMEOUT_SECONDS,
        check=False,
        env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")},
    )


def _send_ntfy(title: str, message: str, level: Level):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    server = os.environ.get("NTFY_SERVER", DEFAULT_NTFY_SERVER).rstrip("/")
    # 用 JSON 發送，標題才能使用中文
    payload = {"topic": topic, "title": title, "message": message, "priority": int(level)}
    request = urllib.request.Request(
        server,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS).close()


def notify(title: str, message: str, level: Level = Level.INFO):
    """盡力通知使用者；任何通知管道失敗都只印出訊息，不中斷主流程。"""
    print(f"🔔 {title}：{message}")
    for channel in (_send_desktop, _send_ntfy):
        try:
            channel(title, message, level)
        except Exception as e:
            print(f"（{channel.__name__} 失敗：{e}）")


load_dotenv()
