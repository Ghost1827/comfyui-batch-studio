"""Run the Colab CLI with a local HTTP proxy and a client-side timeout.

DSH_LOCAL_PROXY overrides the default proxy URL (http://127.0.0.1:7890).
Traffic to the runtime's loopback port forward goes directly. Use --direct
before the Colab subcommand to bypass proxies for every host.

    python cloud/colab_via_proxy.py --direct ssh -s my-colab-session
"""
import os
import shutil
import subprocess
import sys


def _colab_environment(direct):
    env = {
        key: value for key, value in os.environ.items()
        if not key.lower().endswith("_proxy") and key.lower() != "node_use_env_proxy"
    }
    bypass = "*" if direct else "127.0.0.1,localhost,::1"
    env.update(NO_PROXY=bypass, no_proxy=bypass)
    if not direct:
        proxy = os.environ.get("DSH_LOCAL_PROXY", "http://127.0.0.1:7890")
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy)
    return env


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
direct = bool(args and args[0] == "--direct")
if direct:
    args.pop(0)
hard_timeout = _compute_hard_timeout(args)
colab = shutil.which("colab") or "colab"
proc = subprocess.Popen([colab, *args], env=_colab_environment(direct))
try:
    sys.exit(proc.wait(timeout=hard_timeout))
except subprocess.TimeoutExpired:
    print(
        f"\n[colab_via_proxy] HARD TIMEOUT after {hard_timeout}s - terminating the Colab CLI.",
        file=sys.stderr,
        flush=True,
    )
    proc.kill()
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    sys.exit(124)
