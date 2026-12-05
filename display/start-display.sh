#!/usr/bin/env bash
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONDONTWRITEBYTECODE=1
display_dir="$(dirname "$0")"
case "${1:-}" in start|restart|status|stop) ;; *) set -- start "$@" ;; esac
exec python3 -B "$display_dir/../scripts/gm.py" display/lifecycle.py "$@"
