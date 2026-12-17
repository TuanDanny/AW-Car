import unittest

from vehicle_sim.telemetry import NAMES, QUALITY, range_telemetry


class VehicleTelemetryTests(unittest.TestCase):
    def test_exact_age_boundaries(self):
        started = [1000000]*4
        sampled = [1010000]*3 + [1033000]
        distance = [100, 200, 300, 400]
        for base, limit in ((started[0], 250000), (started[0], 750000), (sampled[3], 800000)):
            for offset in (-1, 0, 1):
                now = base + limit + offset
                with self.subTest(limit=limit, offset=offset):
                    sensors, statuses, shown, control = range_telemetry(distance, [0]*4, started, sampled, now, 0)
                    self.assertEqual(control, [now-started[0] <= 250000]*4)
                    for i, name in enumerate(NAMES[:3]):
                        fresh = now-started[i] <= 750000
                        self.assertEqual(sensors['ultrasonic'][name],
                                         {'status': 'ok' if fresh else 'stale', 'mm': distance[i] if fresh else None})
                    fresh = now-sampled[3] <= 800000
                    self.assertEqual(sensors['tof_status'], 0 if fresh else -6)
                    self.assertEqual(sensors['tof_mm'], distance[3] if fresh else None)
                    self.assertEqual(shown[3], sensors['tof_mm'])
                    self.assertEqual(statuses[3], 'ok' if fresh else 'stale')

    def test_invalid_never_displays_distance(self):
        for q in (1, 2, 3):
            for age in (249999, 250000, 250001, 750000, 750001, 900000):
                with self.subTest(quality=q, age=age):
                    sensors, statuses, shown, control = range_telemetry(
                        [100]*4, [q]*4, [1000000]*4, [1033000]*4, 1000000+age, {1: -3, 2: 2, 3: -5}[q])
                    self.assertEqual(shown, [None]*4)
                    self.assertEqual(control, [False]*4)
                    self.assertEqual(statuses, ['stale' if age > 750000 else QUALITY[q]]*3 + [QUALITY[q]])
                    self.assertEqual(sensors['tof_status'], {1: -3, 2: 2, 3: -5}[q])

    def test_missing_initial_sample(self):
        _, statuses, shown, control = range_telemetry([0]*4, [3]*4, [0]*4, [0]*4, 999999, -1)
        self.assertEqual(statuses, ['unavailable']*4)
        self.assertEqual(shown, [None]*4)
        self.assertEqual(control, [False]*4)
