"""Read standalone Brain serial logs and trigger one lab Wi-Fi fault if requested."""
import argparse
import json
from pathlib import Path
import queue
import re
import sys
import threading
import time

import serial

MARKERS = {
    "listen": "connecting -> listening",
    "upload": "Voice upload:",
    "wait": "Voice waiting:",
    "tts": "Speech playback queued:",
}
PRIVATE = re.compile(r"authorization|bearer|device.token|api.key|password|https://", re.I)
OBSERVE = re.compile(
    r"ELF file SHA|free sram|VoiceTurn|Application: >>|Application: <<|Playback cancelled|"
    r"State:|brownout|watchdog|Guru Meditation|rst:|Wi-Fi|got ip|BrainBench|"
    r"Closing audio channel|Network connected|I2S playback stopped",
    re.I,
)


def control_lines(commands):
    for line in sys.stdin:
        commands.put(line.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM6")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    sys.stdout.reconfigure(encoding="utf-8")
    commands = queue.SimpleQueue()
    threading.Thread(target=control_lines, args=(commands,), daemon=True).start()
    deadline = time.monotonic() + args.seconds
    marker = None
    label = ""
    panic_lines = 0
    with args.out.open("x", encoding="utf-8") as output:
        def record(kind, message):
            row = {"host_ms": round(time.monotonic() * 1000), "label": label, "kind": kind, "message": message}
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            print(message, flush=True)

        while time.monotonic() < deadline:
            port = serial.Serial(baudrate=115200, timeout=0.25, write_timeout=0.5)
            port.dtr = False
            port.rts = False
            port.port = args.port
            try:
                port.open()
                record("host", f"{args.port} open")
                while time.monotonic() < deadline:
                    while not commands.empty():
                        instruction = commands.get()
                        if instruction == "quit":
                            return
                        if instruction.startswith("label "):
                            label = instruction[6:][:80]
                            record("host", f"Label {label}")
                        elif instruction.startswith("fault ") and instruction[6:] in MARKERS:
                            marker = MARKERS[instruction[6:]]
                            record("host", f"Armed one Wi-Fi fault at {instruction[6:]}")
                    line = port.readline().decode("utf-8", errors="replace").strip()
                    if not line or PRIVATE.search(line):
                        continue
                    if re.search(r"Guru Meditation|panic'ed|abort\(\)|Stack canary|Brownout detector", line, re.I):
                        panic_lines = 80
                    if panic_lines:
                        record("board", line)
                        panic_lines -= 1
                    elif OBSERVE.search(line):
                        record("board", line)
                    if marker and marker in line:
                        marker = None
                        port.write(b"WIFI-DROP\n")
                        record("host", "Sent WIFI-DROP to Brain USB only")
            except (serial.SerialException, OSError) as error:
                record("host", f"Serial interrupted: {error}")
                time.sleep(1)
            finally:
                port.close()


if __name__ == "__main__":
    main()
