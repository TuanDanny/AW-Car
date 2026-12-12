"""Build the actual Motion review bridge with the repository host compiler."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "utils"))
from build_host import compiler


class MotionSkillsReviewTests(unittest.TestCase):
    def test_review_bridge(self):
        cxx = compiler()
        env = os.environ.copy()
        env["PATH"] = str(cxx.parent) + os.pathsep + env.get("PATH", "")
        directory = ROOT / "build" / "motion-skills-test"
        directory.mkdir(parents=True, exist_ok=True)
        exe = directory / ("review_test.exe" if os.name == "nt" else "review_test")
        subprocess.run([str(cxx), "-std=c++17", "-O2", "-Wall", "-Wextra",
                        "-Wpedantic", "-Werror", "-I",
                        str(ROOT / "esp/motion/main/skills"),
                        str(ROOT / "test/motion_skills/review_test.cpp"),
                        "-o", str(exe)], env=env, check=True)
        subprocess.run([str(exe)], env=env, check=True)
