"""Select a supported local Python before loading a tabletop command."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
if __name__ == "__main__":
    from python_runtime import bootstrap
    bootstrap(quiet_hook=sys.argv[1:] in (["scripts/autosave_checkpoint.py"],
                                         ["scripts/autosave_checkpoint.py", "--session-start"]))
    from gm_runtime import cli
    sys.exit(cli(sys.argv[1:]))
else:
    import gm_runtime
    sys.modules[__name__] = gm_runtime
