#!/usr/bin/env python3
"""Deliver the next batch of player actions. The legacy text CLI acknowledges on flush."""
import json
import pathlib
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import input_batches
from runtime_paths import instance, local_request, rt


def _directives():
    result = []
    try:
        prefs = json.loads(pathlib.Path(rt("roll_prefs.json")).read_text(encoding="utf-8"))
        result.extend(f"[[{c} roll mode: {m}]]" for c, m in prefs.items() if m in ("auto", "players"))
    except (OSError, ValueError, AttributeError):
        pass
    try:
        n = int(pathlib.Path(rt("narration_target")).read_text(encoding="utf-8"))
        if n > 0:
            result.append(f"[[Narration length for this turn: aim for ~{n} words. The table set this — keep it concise; do not pad.]]")
    except (ValueError, OSError):
        pass
    return result


def _post(route, body):
    data = instance()
    if not data:
        return
    try:
        token_path = pathlib.Path(rt(".token"))
        token = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else ""
        local_request(data, route, payload=json.dumps(body).encode(), headers={"X-DND-Token": token}, timeout=1)
    except OSError:
        pass


def notify():
    _post("/queue/consumed", {})


def _waiting(value, campaign):
    data = {"autorun_waiting": value, "expected_campaign": campaign}
    if value:
        interval = 60
        try:
            import re
            from paths import find_campaign
            state = (find_campaign(campaign) / "state.md").read_text(encoding="utf-8")
            match = re.search(r"autorun_interval:\s*(\d+)", state)
            if match:
                interval = int(match.group(1))
        except (ValueError, OSError):
            pass
        data["autorun_cycle"] = {"interval": interval, "ts": time.time()}
    _post("/stats", data)


def poll(*, as_json=False, consumer=None, wait=False, timeout=0):
    def output(batch):
        lines = _directives() + input_batches.lines(batch) if batch else []
        if as_json:
            print(json.dumps({"batch_id": batch["batch_id"] if batch else None,
                              "has_input": bool(batch), "lines": lines}), flush=True)
        elif lines:
            print("\n".join(lines), flush=True)

    campaign = input_batches.campaign()
    deadline = time.monotonic() + (timeout or 540)
    announced = False
    try:
        while True:
            if input_batches.campaign() != campaign:
                output(None)
                return 0
            if consumer:
                batch = input_batches.claim(consumer, campaign)
                if batch:
                    output(batch)
                    return 0
            elif input_batches.deliver(output, campaign):
                notify()
                return 0
            if not wait or time.monotonic() >= deadline:
                output(None)
                return 0
            if not announced:
                _waiting(True, campaign)
                announced = True
            time.sleep(min(.3, max(0, deadline - time.monotonic())))
    finally:
        if announced:
            _waiting(False, campaign)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(poll())
