#!/usr/bin/env python3
"""Wait up to nine minutes for the next player action batch."""
import sys

sys.dont_write_bytecode = True
from check_input import poll

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(poll(wait=True))
