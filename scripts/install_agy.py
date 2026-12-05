"""Select a supported local Python before loading the AGY installer."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
if __name__ == "__main__":
    from python_runtime import bootstrap
    bootstrap()
    from plugin_install import main
    sys.exit(main())
else:
    # Importers use the same module as the command, including its transaction helpers.
    import plugin_install
    sys.modules[__name__] = plugin_install
