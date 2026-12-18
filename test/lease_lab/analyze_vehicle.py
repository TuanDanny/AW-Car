"""Join vehicle-lab trace by (generation, hold_seq); never subtract clock epochs."""
import argparse
import json
from pathlib import Path


def key(row):
    generation, seq = row.get("generation"), row.get("seq")
    if type(generation) is int and type(seq) is int and seq > 0:
        return generation, seq
    return None


def analyze(trace):
    browser, simulator = trace["browser"], trace["simulator"]
    if browser["dropped"] or simulator["dropped"]:
        raise ValueError("Trace overflow: cannot characterize missing frames")
    sends, enqueued, consumed = {}, {}, {}
    duplicates = []
    def insert(target, row, value):
        k = key(row)
        if k is None:
            return
        if k in target:
            duplicates.append(k)
        else:
            target[k] = value
    for e in browser["events"]:
        if e["event"] == "ws_send_returned" and e["kind"] == "drive":
            insert(sends, e, e)
    for e in simulator["events"]:
        if e["event"] == "enqueue":
            insert(enqueued, e, e)
        elif e["event"] == "consume_decide":
            for p in e["batch"]:
                insert(consumed, p, e)
    if duplicates:
        raise ValueError("Ambiguous hold sequence; separate connection traces first")
    frames = []
    prev = None
    for k, b in sends.items():
        r, c = enqueued.get(k), consumed.get(k)
        item = dict(generation=k[0], seq=k[1], browser_ms=b["browser_ms"],
                    client_ms=b.get("client_ms"), action=b.get("action"),
                    receive_us=r["received_us"] if r else None,
                    enqueue_host_us=r["host_us"] if r else None,
                    decision_us=c["tick_us"] if c else None,
                    receive_to_decision_us=c["tick_us"]-r["received_us"] if r and c else None,
                    phase=c["phase"] if c else None, pwm=c["pwm"] if c else None,
                    ack=c["ack"] if c else None, ack_seq=c["ack_seq"] if c else None)
        if prev and prev["generation"] == k[0]:
            item["browser_gap_ms"] = b["browser_ms"]-prev["browser_ms"]
            if r and prev["receive_us"] is not None:
                item["receipt_gap_us"] = r["received_us"]-prev["receive_us"]
        prev = item
        frames.append(item)
    return dict(frames=frames, browser_only=[list(k) for k in sends.keys()-enqueued.keys()],
                enqueue_only=[list(k) for k in enqueued.keys()-sends.keys()],
                enqueue_without_consume=[list(k) for k in enqueued.keys()-consumed.keys()],
                note="Unmatched is not proof of network loss: trace boundaries, rejection, neutral, "
                     "STOP and injected drop can all discard data. Gaps may span distinct holds; "
                     "inspect input/diagnostics. ACK in decision row acknowledges previous TX.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(json.loads(args.trace.read_text(encoding="utf-8"))),
                     ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
