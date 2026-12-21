"""Capture LAB diagnostics, including panic backtraces, while hiding sensitive lines."""
import argparse
import re
import time
from pathlib import Path

import serial

PRIVATE = re.compile(r"authorization|bearer|token|api.?key|password|ssid|https?://", re.I)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM6")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reset", action="store_true", help="reset the LAB board once after opening")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    end = time.monotonic() + args.seconds
    with args.out.open("x", encoding="utf-8") as out:
        reset_pending = args.reset
        while time.monotonic() < end:
            port = serial.Serial(baudrate=115200, timeout=0.25, write_timeout=0.5)
            port.dtr = False
            port.rts = False
            port.port = args.port
            try:
                port.open()
                if reset_pending:
                    port.rts = True
                    time.sleep(0.15)
                    port.rts = False
                    reset_pending = False
                while time.monotonic() < end:
                    line = port.readline().decode("utf-8", errors="replace").rstrip()
                    if not line:
                        continue
                    if PRIVATE.search(line):
                        line = "[sensitive line suppressed]"
                    out.write(line + "\n")
                    out.flush()
            except (serial.SerialException, OSError) as error:
                out.write(f"[serial interrupted: {error}]\n")
                out.flush()
                time.sleep(1)
            finally:
                port.close()


if __name__ == "__main__":
    main()
