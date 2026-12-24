"""Start a packaged JMO on empty data and see that it really comes up.

    python tools/check_app.py dist/JMO/JMO
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main() -> None:
    program = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        data = Path(folder)
        (data / "settings.json").write_text(json.dumps(
            {"setup_done": True, "start_ai": False, "ai_app": "ollama"}))
        app = subprocess.Popen([program, *sys.argv[2:], "--data", data])
        try:
            end = time.monotonic() + 60
            # The first backup is made once everything has started.
            while not list(data.glob("backups/*.zip")):
                if app.poll() is not None:
                    sys.exit(f"JMO stopped by itself with code {app.returncode}.")
                if time.monotonic() > end:
                    sys.exit("JMO didn't finish starting within a minute.")
                time.sleep(0.5)
            time.sleep(3)
            if app.poll() is not None:
                sys.exit(f"JMO stopped by itself with code {app.returncode}.")
            print("JMO started and keeps running.")
        finally:
            app.terminate()
            app.wait(20)


if __name__ == "__main__":
    main()
