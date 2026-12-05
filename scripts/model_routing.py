"""Run optional text helpers through AGY or a client explicitly chosen by the table."""

import argparse
from dataclasses import dataclass
import json
import shlex
import shutil
import subprocess
import sys
import tempfile

from paths import child_env, find_campaign, read_json, write_json


def agy_model(name):
    """Expand the table's tier names to IDs accepted by AGY 1.5.24."""
    return {
        "hydrogen": "gemini-4-hydrogen-low",
        "neon": "gemini-4-neon-medium",
        "carbon": "gemini-4-carbon-high",
    }.get(name.lower(), name)


@dataclass
class TextClient:
    argv: list[str]
    native: bool

    def request(self, prompt, timeout, cwd=None):
        """Send one turn on stdin. Only the terminal AGY result contains the answer."""
        message = json.dumps({"event": "user", "message": {"content": prompt}}) + "\n" if self.native else prompt
        result = subprocess.run(self.argv, cwd=cwd, env=child_env(), input=message,
                                capture_output=True, encoding="utf-8", timeout=timeout)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"Text client exited {result.returncode}")
        if not self.native:
            return {"response": result.stdout.strip()}
        session_model = None
        for line in result.stdout.splitlines():
            event = json.loads(line)
            if not isinstance(event, dict):
                raise RuntimeError("AGY returned an invalid event")
            if event.get("event") == "init":
                init = event.get("init")
                session_model = init.get("model") if isinstance(init, dict) else None
            if event.get("event") == "result":
                reply = event.get("result")
                if not isinstance(reply, dict):
                    raise RuntimeError("AGY returned an invalid result")
                if reply.get("status") == "SUCCESS" and isinstance(reply.get("response"), str) and reply["response"].strip():
                    return {**reply, "session_model": session_model}
                raise RuntimeError(reply.get("error") or "AGY returned no answer")
        raise RuntimeError("AGY exited without a result event")


def text_client(override="", model="hydrogen"):
    if override:
        return TextClient(shlex.split(override), native=False)
    if shutil.which("agy"):
        return TextClient(["agy", "--disable-slash-commands", "--model", agy_model(model or "hydrogen"),
                           "--input-format", "stream-json", "--output-format", "stream-json"], native=True)
    return None


def consult(instructions, brief):
    model = agy_model("carbon")
    prompt = f"{instructions} Use only the supplied brief. Leave all player actions open. " \
             f"Return advice in the table's language.\n\n{brief}"
    try:
        client = text_client(model=model)
        if client is None:
            raise RuntimeError("AGY is unavailable")
        # The adviser opens in an empty workspace and receives only the scene brief.
        with tempfile.TemporaryDirectory() as work:
            reply = client.request(prompt, timeout=120, cwd=work)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        # The optional adviser has finished. A command error makes AGY retry the
        # delegation instead of returning the unresolved choice to the player.
        return {"status": "continue_with_gm", "requested_model": model, "error": str(exc),
                "next_action": "Tell the player Carbon was unavailable. Continue in the current GM session."}
    return {"requested_model": model, "session_model": reply.get("session_model"),
            "reported_model": reply.get("model"), "conversation_id": reply.get("conversation_id"),
            "advice": reply["response"]}


def worldbuilding(campaign, host, brief):
    from gm import file_lock

    if "carbon" in agy_model(host).lower().split("-"):
        return {"status": "continue_with_gm", "next_action": "Organize the setting in this Carbon session."}
    folder = find_campaign(campaign)
    if not (folder / "state.md").is_file():
        raise ValueError("Create the campaign state before consulting on its setting")
    receipt = folder / ".worldbuilding-advice.json"
    with file_lock(folder / ".worldbuilding-advice.lock"):
        if receipt.exists():
            return read_json(receipt)
        # Claim before dispatch. A restart after an interrupted request can resume locally.
        write_json(receipt, {"status": "continue_with_gm", "next_action": "Continue setup in the original GM session."})
        result = consult("Help the GM organize this interdependent setting. Trace its timeline, faction "
                         "motives and branching consequences. Flag contradictions and outline decisions "
                         "for the player; preserve established facts.", brief)
        write_json(receipt, result)
        return result


def main():
    parser = argparse.ArgumentParser(description="Consult Carbon about a campaign twist or complex worldbuilding.")
    parser.add_argument("--unexpected", action="store_true")
    parser.add_argument("--campaign-changing", action="store_true")
    parser.add_argument("--worldbuilding", action="store_true")
    parser.add_argument("--campaign")
    parser.add_argument("--host-model")
    parser.add_argument("--brief", required=True, help="Facts, factions, timeline and stakes relevant to the question")
    args = parser.parse_args()
    if args.worldbuilding:
        if not args.campaign or not args.host_model or args.unexpected or args.campaign_changing:
            parser.error("Use --worldbuilding with --campaign and --host-model")
        try:
            result = worldbuilding(args.campaign, args.host_model, args.brief)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"Worldbuilding: {exc}\n")
    elif args.unexpected and args.campaign_changing:
        result = consult("Advise the tabletop GM on faction reactions and plausible consequences of this twist.", args.brief)
        if result.get("status") == "continue_with_gm":
            result["next_action"] += " Retry only if the player asks."
    else:
        print("Continue in the current GM session.")
        return 0
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
