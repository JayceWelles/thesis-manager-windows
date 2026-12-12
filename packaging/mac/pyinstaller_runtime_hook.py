# PyInstaller 运行时钩子（仅在冻结的 macOS .app 内执行）。
#
# 作用（在入口脚本运行之前执行）：
# 1. 数据目录指向 ~/Library/Application Support/ThesisManager（可写、升级不丢、
#    卸载 App 不删数据），而不是包内只读位置。
# 2. 前端 dist 目录指向包内 frontend/dist（THESIS_FRONTEND_DIST_DIR）。
# 3. 无窗口应用没有终端：stdout/stderr 重定向到数据目录 logs/thesis-manager.log。
# 4. 首次启动自动打开浏览器（后台线程等端口起来后 open 一次）。
#
# 注意：这只是构建期配置，不是业务代码；不改动 backend/ 源码。

import os
import sys
import threading
import time
import urllib.request

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    _home = os.path.expanduser("~")
    _data_dir = os.path.join(_home, "Library", "Application Support", "ThesisManager")
    _log_dir = os.path.join(_data_dir, "logs")
    os.makedirs(_log_dir, exist_ok=True)

    os.environ.setdefault("THESIS_DATA_DIR", _data_dir)
    os.environ.setdefault(
        "THESIS_FRONTEND_DIST_DIR",
        os.path.join(sys._MEIPASS, "frontend", "dist"),
    )
    os.environ.setdefault("THESIS_ENV", "production")

    # 无窗口应用：日志写文件，否则启动失败都看不到原因。
    _log_path = os.path.join(_log_dir, "thesis-manager.log")
    _log_file = open(_log_path, "a", buffering=1, encoding="utf-8")
    sys.stdout = _log_file
    sys.stderr = _log_file

    def _open_browser_when_ready():
        import webbrowser

        port = os.environ.get("THESIS_PORT", "8765")
        url = f"http://127.0.0.1:{port}/"
        for _ in range(30):
            try:
                with urllib.request.urlopen(url + "api/v1/health", timeout=2) as resp:
                    if resp.status == 200:
                        webbrowser.open(url)
                        return
            except Exception:
                pass
            time.sleep(1)

    threading.Thread(target=_open_browser_when_ready, daemon=True).start()
