"""Run Brain V2 listen policy and real UART codec on the host; no board I/O."""
from pathlib import Path
import os
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ListenTests(unittest.TestCase):
    def run_host(self, name, sources):
        fixed = Path("C:/Users/tuand/.codex/worktrees/xiaozhi-ai/AW-Car/build/toolchain/llvm-mingw-20261020-ucrt-x86_64/bin/clang++.exe")
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++") or (str(fixed) if fixed.is_file() else None)
        if not compiler:
            self.skipTest("C++17 compiler unavailable")
        output = ROOT / "build/host"
        output.mkdir(parents=True, exist_ok=True)
        exe = output / (name + (".exe" if os.name == "nt" else ""))
        env = os.environ.copy()
        env["PATH"] = str(Path(compiler).parent) + os.pathsep + env.get("PATH", "")
        subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
                        "-I", str(ROOT / "esp/brain/main"), "-I", str(ROOT / "esp/shared/include"),
                        *[str(ROOT / path) for path in sources], "-o", str(exe)], check=True, env=env)
        result = subprocess.run([str(exe)], check=True, env=env, text=True, capture_output=True)
        self.assertIn("PASS", result.stdout)

    def test_state_throttle_and_repeat_gate(self):
        self.run_host("brain_listen_policy", ["esp/brain/test/listen_button.cpp"])

    def test_uart_frames_and_reconnect(self):
        self.run_host("brain_listen_wire", ["esp/brain/test/listen_wire.cpp", "esp/shared/src/protocol.cpp"])
