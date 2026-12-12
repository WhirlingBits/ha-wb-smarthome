"""Browser test of the display layout editor (frontend/wb-display-editor.js) in headless Chrome.

Skipped where Chrome is not installed. The page tests/frontend/display_editor.html runs the
editor against a fake Home Assistant and writes its checks as JSON.
"""

from __future__ import annotations

import functools
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import threading

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHROME = next((c for c in ("google-chrome", "chromium", "chromium-browser") if shutil.which(c)), None)


@pytest.mark.skipif(CHROME is None, reason="no Chrome")
def test_display_editor_in_the_browser(socket_enabled) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/tests/frontend/display_editor.html"
        out = subprocess.run(
            [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--window-size=1400,900",
             "--virtual-time-budget=15000", "--dump-dom", url],
            capture_output=True, text=True, timeout=120, check=False,
        ).stdout
    finally:
        server.shutdown()
    match = re.search(r'<pre id="result">(.*?)</pre>', out, re.S)
    assert match, out[-2000:]
    text = match.group(1).replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    checks = json.loads(text)
    failed = [c["what"] for c in checks if not c["ok"]]
    assert not failed, failed
    assert len(checks) >= 12
