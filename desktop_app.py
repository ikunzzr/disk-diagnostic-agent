import sys
import os

# ==========================================
# 核心修复：拦截所有打印输出，防止 GBK 编码崩溃
# ==========================================
if getattr(sys, 'frozen', False):
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')
# ==========================================

import threading
import time
import webview
from web_app import app

def start_flask():
    app.run(port=5000, debug=False, use_reloader=False)

if __name__ == '__main__':
    t = threading.Thread(target=start_flask, daemon=True)
    t.start()
    time.sleep(1)
    window = webview.create_window(
        title="C盘体检助手",
        url="http://127.0.0.1:5000",
        width=1280,
        height=850,
        resizable=True
    )
    webview.start()