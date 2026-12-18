"""Build and run the deterministic native lease lab without ESP hardware."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
from build_host import compiler  # Reuse the repository's C++ compiler discovery.


def main() -> int:
    output = ROOT / "build" / "lease_lab"
    output.mkdir(parents=True, exist_ok=True)
    cxx = compiler()
    executable = output / ("lease_lab_native.exe" if os.name == "nt" else "lease_lab_native")
    sources = [
        ROOT / "esp" / "shared" / "src" / "protocol.cpp",
        ROOT / "esp" / "shared" / "src" / "control.cpp",
        ROOT / "esp" / "motion" / "main" / "reflex" / "front_avoidance.cpp",
        ROOT / "esp" / "motion" / "main" / "reflex" / "recovery.cpp",
        ROOT / "test" / "lease_lab" / "native.cpp",
    ]
    command = [
        str(cxx), "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(ROOT / "esp" / "shared" / "include"),
        *map(str, sources), "-o", str(executable),
    ]
    environment = os.environ.copy()
    environment["PATH"] = str(cxx.parent) + os.pathsep + environment.get("PATH", "")
    print("Compiler:", cxx)
    print("Build:", " ".join(command))
    subprocess.run(command, cwd=ROOT, env=environment, check=True)
    subprocess.run([str(executable)], cwd=ROOT, env=environment, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
