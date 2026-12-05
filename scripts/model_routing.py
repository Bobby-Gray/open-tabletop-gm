"""Run optional text helpers through AGY or a client explicitly chosen by the table."""

import argparse
from dataclasses import dataclass
import json
import shlex
import shutil
import subprocess
import sys
import tempfile

from paths import child_env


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
            if event.get("event") == "init":
                session_model = event.get("init", {}).get("model")
            if event.get("event") == "result":
                reply = event["result"]
                if reply.get("status") == "SUCCESS" and reply.get("response"):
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


def main():
    parser = argparse.ArgumentParser(description="Consult Carbon about an unexpected campaign-changing turn.")
    parser.add_argument("--unexpected", action="store_true")
    parser.add_argument("--campaign-changing", action="store_true")
    parser.add_argument("--brief", required=True, help="The visible choice, factions and relevant stakes")
    args = parser.parse_args()
    if not (args.unexpected and args.campaign_changing):
        print("Continue in the current GM session.")
        return 0
    model = agy_model("carbon")
    prompt = (
        "Advise the tabletop GM on faction reactions and plausible consequences of this twist. "
        "Use only the supplied brief. Leave all player actions open. Return advice in the table's language.\n\n"
        + args.brief
    )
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
        print(json.dumps({"status": "continue_with_gm", "requested_model": model, "error": str(exc),
                          "next_action": "Tell the player Carbon was unavailable. Continue this turn now "
                                         "in the current GM session. Retry only if the player asks."}))
        return 0
    print(json.dumps({"requested_model": model, "session_model": reply.get("session_model"),
                      "reported_model": reply.get("model"),
                      "conversation_id": reply.get("conversation_id"), "advice": reply["response"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
