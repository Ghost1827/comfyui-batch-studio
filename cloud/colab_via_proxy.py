"""Run the Colab CLI through the local HTTP proxy while keeping the runtime's
localhost port-forward (127.0.0.1:<port>) on a direct connection.

Why this exists
---------------
`colab_noproxy.py` strips every proxy variable and pins NO_PROXY=*, i.e. it
forces a *direct* connection to colab.research.google.com. That worked on the
previous network. On the current network the direct route to Google is blocked
(TCP 443 to colab.research.google.com times out), while the local proxy at
127.0.0.1:7890 reaches it fine (HTTP 200 / generate_204 OK).

The original NO_PROXY=* rule exists to stop the proxy from swallowing the
runtime's local port forward, which is what actually broke exec previously.
This launcher preserves that: localhost/127.0.0.1 stay in NO_PROXY, and only
external hosts go through the proxy.

Environment duplicates (HTTP_PROXY / http_proxy as separate Win32 entries) are
still cleared via os.environ, so CPython's upper-casing collision cannot undo
the settings.
"""
import os
import subprocess
import sys

import shutil; COLAB = shutil.which("colab") or "colab"
PROXY = os.environ.get("DSH_LOCAL_PROXY", "http://127.0.0.1:7890")

for key in list(os.environ):
    low = key.lower()
    if low.endswith("_proxy") or low == "node_use_env_proxy":
        os.environ.pop(key, None)

# External traffic -> proxy. Local runtime link -> direct.
os.environ["HTTP_PROXY"] = PROXY
os.environ["HTTPS_PROXY"] = PROXY
os.environ["http_proxy"] = PROXY
os.environ["https_proxy"] = PROXY
os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
os.environ["no_proxy"] = "127.0.0.1,localhost,::1"


def _compute_hard_timeout(argv):
    """Client-side watchdog timeout so a dead proxy socket or queued exec cannot hang forever."""
    env_val = os.environ.get("COLAB_HARD_TIMEOUT", "").strip()
    if env_val:
        try:
            v = int(env_val)
            return v if v > 0 else None
        except ValueError:
            pass
    # If caller passed --timeout N, give colab.exe 90s grace before force-killing.
    for i, tok in enumerate(argv):
        if tok == "--timeout" and i + 1 < len(argv):
            try:
                return int(float(argv[i + 1])) + 90
            except ValueError:
                pass
        elif tok.startswith("--timeout="):
            try:
                return int(float(tok.split("=", 1)[1])) + 90
            except ValueError:
                pass
    # Default hard cap for `exec` without --timeout: 30 min (prevents infinite hang).
    if argv and argv[0] == "exec":
        return 1800
    # Default hard cap for non-interactive `ssh -s <sess> -- <cmd>`: 180s (short control commands).
    if argv and argv[0] == "ssh" and "--" in argv and "--proxy-mode" not in argv:
        return 180
    return None


args = sys.argv[1:]
hard_timeout = _compute_hard_timeout(args)
proc = subprocess.Popen([COLAB] + args)
try:
    sys.exit(proc.wait(timeout=hard_timeout))
except subprocess.TimeoutExpired:
    print(
        f"\n[colab_via_proxy] HARD TIMEOUT after {hard_timeout}s - killing hung colab.exe "
        "(likely dead proxy socket or queued remote exec).",
        file=sys.stderr,
        flush=True,
    )
    proc.kill()
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    sys.exit(124)
