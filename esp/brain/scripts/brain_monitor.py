import json
import re
import time
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import serial
from serial.tools.list_ports import comports

lock = threading.Lock()
status = "Đang tìm Brain qua USB"
history = deque(maxlen=2)
ansi = re.compile(r"\x1b\[[0-9;]*m")


def monitor():
    global status
    while True:
        port = next((p.device for p in comports() if (p.serial_number or "").upper() == "10:20:BA:32:77:D8"), None)
        try:
            if not port:
                raise OSError()
            with serial.Serial(port, 115200, timeout=1) as board:
                with lock:
                    status = f"Đã kết nối {port} · đang chờ trạng thái"
                while True:
                    line = ansi.sub("", board.readline().decode("utf-8", "replace")).strip()
                    with lock:
                        msg = re.search(r": (>>|<<) (.+)$", line)
                        if msg:
                            history.append(["Bạn" if msg[1] == ">>" else "Xiaozhi", msg[2]])
                        elif "Rebooting..." in line:
                            status = "Brain đang khởi động lại"
                        elif "OLED unavailable" in line or "OLED initialization failed" in line:
                            status = "OLED chưa phản hồi · Brain tiếp tục khởi động"
                        elif "State:" in line and " -> " in line:
                            status = line.rsplit(" -> ", 1)[1].strip()
                        elif "no saved" in line.lower() or "no credentials" in line.lower():
                            status = "Brain đang chờ cấu hình Wi-Fi"
                        elif "got ip" in line.lower():
                            status = "Brain đã nhận IP Wi-Fi"
        except (OSError, serial.SerialException):
            with lock:
                status = "Đang chờ USB Brain hoặc cổng đang bận"
            time.sleep(2)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api":
            with lock:
                body = json.dumps({"status": status, "history": list(history)}).encode()
            mime = "application/json"
        elif self.path == "/":
            body = Path(__file__).with_suffix(".html").read_bytes()
            mime = "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 18765), Handler)
    threading.Thread(target=monitor, daemon=True).start()
    server.serve_forever()
