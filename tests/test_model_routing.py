"""AGY receives a single UTF-8 turn. Tests use a local client and record the requested tier."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import model_routing as routing


@pytest.mark.parametrize("flags", [[], ["--unexpected"], ["--campaign-changing"]])
def test_ordinary_or_planned_scenes_stay_with_gm(flags):
    with patch.object(sys, "argv", ["route", "--brief", "Scene", *flags]), patch.object(routing, "text_client") as client:
        assert routing.main() == 0
        client.assert_not_called()


def test_native_protocol_and_missing_receipt(tmp_path, capsys):
    worker = tmp_path / "stream.py"
    worker.write_text(
        'import json, sys\n'
        'turn, = sys.stdin.readlines()\n'
        'msg = json.loads(turn)\n'
        'assert msg["event"] == "user" and msg["message"]["content"] == "港口"\n'
        'print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"建议"}}))\n',
        encoding="utf-8",
    )
    client = routing.TextClient([sys.executable, str(worker)], native=True)
    assert client.request("港口", 10)["response"] == "建议"
    with patch.object(sys, "argv", ["route", "--unexpected", "--campaign-changing", "--brief", "港口"]), \
         patch.object(routing, "text_client", return_value=None):
        assert routing.main() == 0
    fallback = json.loads(capsys.readouterr().out)
    assert fallback["status"] == "continue_with_gm" and "unavailable" in fallback["error"]
    assert "advice" not in fallback


def test_turn_reports_requested_model_and_original_host_reply(capsys):
    response = {"status": "SUCCESS", "response": "The harbor council calls a vote.", "conversation_id": "turn-1"}
    with patch.object(sys, "argv", ["route", "--unexpected", "--campaign-changing", "--brief", "The rivals ally"]), \
         patch("shutil.which", return_value="/bin/agy"), patch.object(subprocess, "run") as run:
        events = [{"event": "init", "init": {"model": "gemini-4-carbon-high"}},
                  {"event": "result", "result": response}]
        run.return_value = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")
        assert routing.main() == 0
    args, kwargs = run.call_args
    assert args[0][args[0].index("--model") + 1] == "gemini-4-carbon-high"
    assert "The rivals ally" in json.loads(kwargs["input"])["message"]["content"]
    result = json.loads(capsys.readouterr().out)
    assert result["session_model"] == "gemini-4-carbon-high"
    assert result["reported_model"] is None
    assert result["requested_model"] == "gemini-4-carbon-high"
    assert result["advice"] == response["response"]


@pytest.mark.parametrize("event, outcome", [
    ({"event": "result"}, "continue_with_gm"),
    ({"event": "result", "result": {"status": "DENIED"}}, "continue_with_gm"),
    ({"event": "result", "result": {"status": "SUCCESS", "response": "Trace the succession."}}, "advice"),
])
def test_complex_setup_calls_once_and_reuses_the_outcome(tmp_path, monkeypatch, event, outcome):
    camp = tmp_path / "campaigns/sea"
    camp.mkdir(parents=True)
    (camp / "state.md").write_text("unrelated private GM facts", encoding="utf-8")
    monkeypatch.setenv("AGY_GM_DATA_OVERRIDE", str(tmp_path))
    with patch("shutil.which", return_value="/bin/agy"), patch.object(subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(event), "")
        assert routing.worldbuilding("sea", "gemini-4-carbon-high", "local")["status"] == "continue_with_gm"
        run.assert_not_called()
        first = routing.worldbuilding("sea", "neon", "The succession changes three alliances.")
        second = routing.worldbuilding("sea", "neon", "Resume setup")
        assert first == second
        assert first.get("status", "advice") == outcome
        run.assert_called_once()
        assert "unrelated private GM facts" not in run.call_args.kwargs["input"]
