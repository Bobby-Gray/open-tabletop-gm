"""Exercise player input and mobile character sheets through the real Flask routes."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("flask")
pytest.importorskip("flask_cors")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def display(tmp_path, monkeypatch):
    project = tmp_path / "Game Space"
    (project / ".agents").mkdir(parents=True)
    (project / ".agents" / "agy-gm-project.json").write_text('{"data_root":"saves"}', encoding="utf-8")
    monkeypatch.setenv("AGY_GM_WORKSPACE", str(project))
    spec = importlib.util.spec_from_file_location("display_delivery_fixture", ROOT / "display/gm-display-app.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    return mod, project / "saves"


@pytest.mark.parametrize("ioencoding", ["ascii", "utf-8"])
def test_ready_batches_claim_ack_and_retry(display, ioencoding):
    mod, _ = display
    cli = [sys.executable, "-B", str(ROOT / "scripts/gm_display_turn.py")]
    env = dict(os.environ, PYTHONIOENCODING=ioencoding, PYTHONUTF8="0")
    def poll(reader):
        return json.loads(subprocess.check_output(cli + ["poll", "--json", "--consumer", reader], env=env))
    with mod.app.test_client() as client:
        client.environ_base["HTTP_X_DND_DEVICE"] = "synthetic-device"
        for action in ("走进门", "查看桌子"):
            assert client.post("/player-input/stage", json={"character": "小林", "text": action}).status_code == 204
            assert client.post("/player-input/ready", json={"character": "小林"}).status_code == 204
        with ThreadPoolExecutor(2) as pool:
            both = list(pool.map(poll, ["reader1", "reader2"]))
        assert sorted(b["has_input"] for b in both) == [False, True]
        winner = "reader1" if both[0]["has_input"] else "reader2"
        first = poll(winner)
        assert first["lines"] == ["[小林]: 走进门"]
        http = client.post("/player-input/drain", json={"consumer": winner}).get_json()
        assert http["batch_id"] == first["batch_id"]
        wrong = {"batch_id": first["batch_id"], "consumer": "other"}
        assert client.post("/queue/consumed", json=wrong).status_code == 409
        ack = {"batch_id": first["batch_id"], "consumer": winner}
        assert client.post("/queue/consumed", json=ack).status_code == 204
        second = poll(winner)
        assert second["lines"] == ["[小林]: 查看桌子"]
        assert second["batch_id"] > first["batch_id"]
        assert client.post("/queue/consumed", json=ack).status_code == 204
        assert poll(winner) == second
        subprocess.run(cli + ["ack", str(second["batch_id"]), "--consumer", winner], env=env, check=True)
        assert not poll(winner)["has_input"]


def test_output_failure_does_not_acknowledge_direct_input(display):
    mod, _ = display
    client = mod.app.test_client()
    assert client.post("/player-input", json={"character": "Mira", "text": "Look up"}).status_code == 204
    ids = []
    def failed_write(batch):
        ids.append(batch["batch_id"])
        raise BrokenPipeError("reader closed")
    with pytest.raises(BrokenPipeError):
        mod.input_batches.deliver(failed_write)
    assert mod.input_batches.claim("retry")["batch_id"] == ids[0]


def test_mobile_sheets_switches_and_pending_actions_are_campaign_scoped(display):
    mod, data = display
    client = mod.app.test_client()
    roster = data / "characters"
    roster.mkdir()
    for name in ("Mira", "小林", "备用"):
        (roster / os.fsdecode((name + ".md").encode("utf-8"))).write_text("名册 " + name, encoding="utf-8")
    for campaign in ("harbor", "雾港"):
        party = data / "campaigns" / os.fsdecode(campaign.encode("utf-8")) / "characters"
        party.mkdir(parents=True)
        (party.parent / "state.md").write_text("**System Module:** dnd5e", encoding="utf-8")
        for name in ("Mira", "小林"):
            (party / os.fsdecode((name + ".md").encode("utf-8"))).write_text(campaign + " " + name, encoding="utf-8")
        assert client.post("/chunk", json={"campaign": campaign}).status_code == 204
        for name in ("Mira", "小林", "备用"):
            sheet = client.get("/character/" + name)
            source = "roster" if name == "备用" else "campaign"
            assert sheet.headers["X-GM-Sheet-Source"] == source
            assert sheet.get_data(as_text=True) == ("名册" if name == "备用" else campaign) + " " + name
        assert client.get("/character/..").status_code == 400
        assert client.post("/chunk", json={"text": campaign}).status_code == 204
        assert client.post("/stats", json={"players": [{"name": campaign}]}).status_code == 204
        assert client.post("/player-input", json={"text": campaign}).status_code == 204
    for campaign in ("harbor", "harbor", "雾港"):
        assert client.post("/chunk", json={"campaign": campaign}).status_code == 204
        assert [p["name"] for p in mod._current_stats["players"]] == [campaign]
        assert [e["text"] for e in mod._tail_buffer] == [campaign]
        assert [e["text"] for e in mod._text_log] == [campaign]
        assert [e["text"] for e in mod.input_batches.pending()] == [campaign]


def test_prescribed_roll_is_idempotent_and_cannot_cross_campaigns(display):
    mod, folder = display
    client = mod.app.test_client()
    for name in ("A", "B"):
        directory = folder / "campaigns" / name
        directory.mkdir(parents=True)
        (directory / "state.md").write_text(name, encoding="utf-8")
    assert client.post("/chunk", json={"campaign": "A"}).status_code == 204
    req = client.post("/dice-request", json={"characters": ["小林", "Jia"], "spec": "1d6"}).get_json()
    rid = req["request_id"]
    payload = {"character": "小林", "request_id": rid}
    assert client.post("/player-input/dice", json=dict(payload, character="Other")).status_code == 409
    first = client.post("/player-input/dice", json=payload).get_json()
    second = client.post("/player-input/dice", json=payload).get_json()
    assert first == second and first["spec"] == "1d6"
    assert len(mod._tail_buffer) == 1
    assert client.get("/dice-request/" + rid).get_json()["pending"] == ["Jia"]
    assert client.post("/chunk", json={"campaign": "B"}).status_code == 204
    assert client.post("/player-input/dice", json=dict(payload, character="Jia")).status_code == 404
    assert client.get("/dice-request/" + rid).status_code == 404
    assert list(mod._tail_buffer) == []
    assert not (folder / "campaigns/B/session_tail.json").exists()


def test_campaign_switch_resets_staged_player_threshold(display):
    mod, folder = display
    client = mod.app.test_client()
    client.environ_base["HTTP_X_DND_DEVICE"] = "synthetic-device"
    for name in ("A", "B"):
        (folder / "campaigns" / name).mkdir(parents=True)
    client.post("/chunk", json={"campaign": "A"})
    client.post("/stats", json={"players": [{"name": "A1"}, {"name": "A2"}]})
    client.post("/stats", json={"autorun_threshold": 3, "autorun_cycle": {"interval": 60}})
    client.post("/chunk", json={"campaign": "B"})
    assert client.post("/stats", json={"autorun_waiting": True, "expected_campaign": "A"}).status_code == 409
    assert client.post("/chunk", json={"text": "late", "expected_campaign": "A"}).status_code == 409
    assert mod._autorun_cycle is None and mod._autorun_threshold is None
    assert client.post("/player-input/stage", json={"character": "B1", "text": "Go"}).status_code == 204
    assert client.post("/player-input/ready", json={"character": "B1"}).status_code == 204
    assert mod.input_batches.claim("gm")["entries"] == [{"character": "B1", "text": "Go"}]


def test_turn_cli_updates_live_sidebar_once_per_actor_turn(display, monkeypatch):
    mod, _ = display
    client = mod.app.test_client()
    path = ROOT / "display/push_stats.py"
    spec = importlib.util.spec_from_file_location("turn_stats_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)

    def send(url, payload, token):
        assert url.endswith("/stats")
        response = client.post("/stats", json=json.loads(payload))
        assert response.status_code == 204, response.get_data(as_text=True)

    monkeypatch.setattr(cli, "_send", send)
    def push(*args):
        monkeypatch.setattr(sys, "argv", [str(path), *args])
        cli.main()

    def rounds(name):
        actor = next(p for p in mod._current_stats["players"] if p["name"] == name)
        return [effect["duration_remaining"] for effect in actor["effects"]]

    names = ["小林", "米拉"]
    players = [{"name": name, "effects": [{"name": "Bless", "duration_type": "rounds", "duration_remaining": 3}]} for name in names]
    push("--json", json.dumps({"players": players}))
    turn = json.dumps({"order": names, "current": "mi", "round": 0})
    push("--turn-order", turn, "--turn-current", names[0], "--turn-round", "1")
    assert mod._current_stats["turn_order"] == {"order": names, "current": names[0], "round": 1}
    assert rounds(names[0]) == [3]

    # The summary the server persists and sends on SSE reconnect remains complete.
    for _ in range(2):
        push("--turn-current", names[1])
        assert mod._current_stats["turn_order"] == {"order": names, "current": names[1], "round": 1}
        assert rounds(names[1]) == [2]
    saved = json.loads(Path(mod.STATS_FILE).read_text(encoding="utf-8"))
    push("--json", json.dumps(saved))
    assert rounds(names[1]) == [2]

    # A round correction does not start a turn. A full roster restore may move
    # the pointer to a different actor or round without ticking anyone.
    push("--turn-round", "2")
    assert rounds(names[1]) == [2]
    push("--turn-order", json.dumps({"order": [names[0]], "current": names[0], "round": 4}))
    assert rounds(names[0]) == [3]
    for expected_round in (5, 5):
        push("--turn-current", names[0], "--turn-round", str(expected_round))
        assert mod._current_stats["turn_order"] == {"order": [names[0]], "current": names[0], "round": 5}
        assert rounds(names[0]) == [2]
    push("--turn-clear")
    assert mod._current_stats["turn_order"] is None and rounds(names[0]) == [2]
    push("--turn-order", json.dumps({"order": names}), "--turn-current", names[0], "--turn-round", "0")
    assert mod._current_stats["turn_order"]["round"] == 0
    assert rounds(names[0]) == [2]
    # A manually ended concentration can leave its timed effect to expire next turn.
    push("--json", json.dumps({"players": [{"name": names[1], "concentration": None, "effects": [
        {"name": "Shield", "duration_type": "rounds", "duration_remaining": 1, "concentration": True}]}]}))
    push("--turn-current", names[1])
    assert rounds(names[1]) == []


def test_sidebar_uses_tracker_game_time_across_turns_and_reopen(display):
    mod, root = display
    client = mod.app.test_client()
    campaign = root / "campaigns/clock"
    campaign.mkdir(parents=True)
    (campaign / "state.md").write_text("**System Module:** brp", encoding="utf-8")
    def tracker(*args):
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/tracker.py"), "-c", "clock", *args],
                       check=True, capture_output=True)
    def push(**kwargs):
        assert client.post("/stats", json=kwargs).status_code == 204
    def remaining():
        return mod._current_stats["players"][0]["effects"][0]["remaining_seconds"]
    tracker("effect", "start", "Ada", "Ward", "1m")
    assert client.post("/chunk", json={"campaign": "clock"}).status_code == 204
    push(players=[{"name": "Ada"}, {"name": "Bo"}])
    assert remaining() == 60
    push(turn_order={"current": "Bo", "order": ["Ada", "Bo"], "round": 1})
    push(turn_order={"current": "Ada", "round": 2})
    assert remaining() == 60
    tracker("effect", "round", "1")
    push(refresh_effects=True, expected_campaign="clock")
    assert remaining() == 48
    tracker("effect", "round", "1")
    mod._load_stats()
    assert remaining() == 48
    tracker("effect", "round", "5")
    push(refresh_effects=True, expected_campaign="clock")
    assert mod._current_stats["players"][0]["effects"] == []
