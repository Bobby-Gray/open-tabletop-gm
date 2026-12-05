# Initialize the requested feature

The launcher checks a feature's environment before it runs. Exit 3 with a JSON `setup_required` plan means the player must choose whether to initialize it.

If the Python command is missing, try the host's other Python 3 command. With a local uv installation, `uv python find --no-project --managed-python --offline --no-python-downloads --no-cache ">=3.10,<4"` returns an installed interpreter. Run the original launcher with that quoted path. If none is available, tell the player to install Python 3.13.x and keep the original request pending.

1. Keep the original command and its arguments. Before writing any campaign files, show the plan's scope, Python version and absolute executable, environment path, action and packages. For a rebuild, also show the existing version. Ask with AGY's native `ask_question` whether to initialize and continue or cancel.
2. On approval, run the following command through the same launcher, in the same workspace. Substitute the returned `group` and `token`. Respect any terminal or network permission prompts from the host.

   ```bash
   python3 -B "<plugin-root>/scripts/gm.py" --prepare GROUP --confirm TOKEN
   ```

3. On success, retry the original command and continue the player's request. A changed plan returns exit 3 again. Show that plan and ask again. On cancellation, leave the original action pending. If installation fails, report the diagnostic and preserve the player's inputs for a retry.

The menu, dice and continuity hooks work without packages. For D&D setup and saves, preflight with `--check core` before writing. Starting the display requests `display`. A Word import requests `docx`. A PDF import requests `pdf` when the local `pdftotext` reader is unavailable.
