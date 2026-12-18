"""Small offline controls for the trace joiner (no browser/hardware)."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "lease_lab"))
from analyze_vehicle import analyze


class LeaseTraceTests(unittest.TestCase):
    def fixture(self):
        a = dict(generation=4, seq=7)
        b = dict(generation=4, seq=8)
        return {"browser": {"dropped": 0, "events": [
                    dict(a, event="ws_send_returned", kind="drive", browser_ms=800),
                    dict(b, event="ws_send_returned", kind="drive", browser_ms=850)]},
                "simulator": {"dropped": 0, "events": [
                    dict(a, event="enqueue", received_us=1000000, host_us=2000000),
                    dict(event="consume_decide", tick_us=1005000, batch=[a],
                         phase="forward", pwm=[864,864], ack=[0,0], ack_seq=2),
                    dict(b, event="drop")]}}

    def test_join_and_missing(self):
        x = analyze(self.fixture())
        self.assertEqual(x["frames"][0]["receive_to_decision_us"], 5000)
        self.assertEqual(x["frames"][1]["browser_gap_ms"], 50)
        self.assertIsNone(x["frames"][1]["receive_us"])
        self.assertEqual(x["browser_only"], [[4,8]])

    def test_overflow_and_duplicate_are_rejected(self):
        x = self.fixture()
        x["browser"]["dropped"] = 1
        with self.assertRaises(ValueError):
            analyze(x)
        x = self.fixture()
        x["browser"]["events"].append(x["browser"]["events"][0])
        with self.assertRaises(ValueError):
            analyze(x)
