"""Dashboard sensor presentation, independent of the control guard."""

NAMES = ('front', 'left', 'right', 'rear')
QUALITY = ('ok', 'no_echo', 'weak_signal', 'unavailable')


def range_telemetry(distance, quality, started, sampled, now, rear_code):
    """Mirror firmware display ages; control always uses acquisition start."""
    control_valid = [quality[i] == 0 and bool(distance[i]) and
                     0 < started[i] <= now and now-started[i] <= 250000
                     for i in range(4)]
    statuses = [QUALITY[q] for q in quality]
    for i in range(3):
        if started[i] and now-started[i] > 750000:
            statuses[i] = 'stale'
    if quality[3] == 0 and sampled[3] and now-sampled[3] > 800000:
        statuses[3] = 'stale'
    shown = [distance[i] if statuses[i] == 'ok' and distance[i] else None for i in range(4)]
    sensors = {'ultrasonic': {name: {'status': statuses[i], 'mm': shown[i]}
                              for i, name in enumerate(NAMES[:3])},
               'tof_status': -6 if statuses[3] == 'stale' else rear_code,
               'tof_mm': shown[3]}
    return sensors, statuses, shown, control_valid
