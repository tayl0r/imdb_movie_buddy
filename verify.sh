#!/usr/bin/env bash
# Local checks and the deploy's test job (CLAUDE.md § Local checks): every root module must import, and tests/ must
# pass.
set -euo pipefail
cd "$(dirname "$0")"

venv=$(mktemp -d)
trap 'rm -rf "$venv"' EXIT
python3 -m venv "$venv"
# --no-deps, then pip check: a package requirements.txt doesn't pin fails here instead of installing unpinned.
"$venv/bin/pip" install --quiet --disable-pip-version-check --no-deps -r requirements.txt
"$venv/bin/pip" check --disable-pip-version-check

"$venv/bin/python" - <<'PY'
import importlib, os, pathlib, sys
from unittest import mock

sys.path.insert(0, os.getcwd())   # explicit, so PYTHONSAFEPATH can't drop the repo root

# App(token="") raises at import without credentials, so stub only the names slack_bot uses; a misspelled one still
# fails.
slack_bolt = sys.modules["slack_bolt"] = mock.MagicMock(spec=["App"])
slack_bolt.App.return_value = mock.MagicMock(spec=["event", "action", "error"])
sys.modules["slack_bolt.adapter.socket_mode"] = mock.MagicMock(spec=["SocketModeHandler"])

for path in sorted(pathlib.Path(".").glob("[!.]*.py")):   # [!.]: not editor lock files like .#slack_bot.py
    try:
        importlib.import_module(path.stem)
    except SystemExit as e:   # chained, so the traceback names the file that exited, which may be one it imports
        raise RuntimeError(f"importing {path.name} exited ({e.code!r}): keep each script's work under if __name__ == '__main__':") from e
PY

"$venv/bin/python" -m unittest discover -b -s tests -t .
