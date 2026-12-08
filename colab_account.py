# -*- coding: utf-8 -*-
"""Colab CLI 多账号切换器（2026-12-07）

背景：colab-cli 把 OAuth token 存在 Windows 凭据管理器里，
服务名固定为 "google-colab-cli" / 用户名 "oauth_token"，**只支持一个活动账号**。
通过把各账号的 token JSON 存到本机受保护目录并在需要时写回 keyring，即可在多个账号间快速切换，
不必每次重新走浏览器授权。

用法：
    python colab_account.py list            列出已保存的账号（离线秒出）
    python colab_account.py save <名字>      把当前活动账号存成 <名字>（并缓存邮箱）
    python colab_account.py use  <名字>      切到 <名字>（覆盖 keyring 里的 token）
    python colab_account.py whoami          看当前活动账号邮箱与别名
    python colab_account.py logout [--force] 清除当前 keyring 凭据，便于浏览器登新号

新增第二个账号（如小号 alt）标准流程：
    1. python colab_account.py save main      # 先备份当前大号（若已存可跳过）
    2. python colab_account.py logout         # 清空当前凭据
    3. colab usage                                   # 弹浏览器登录小号并授权
    4. python colab_account.py save alt       # 把小号存成 alt

⚠ 保存的 JSON 含 refresh_token 与 client_secret，等同密码。
   目录与文件权限已限制为仅当前用户可读（见 _harden），请勿提交到任何 Git 仓库。
⚠ 切号只影响本机 CLI；Colab 网页端登录状态不受影响。
"""
import json
import os
import re
import sys

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "google-colab-cli"
USERNAME = "oauth_token"
STORE = os.path.expanduser(os.path.join("~", ".config", "colab-cli", "accounts"))
SESSIONS_FILE = os.path.expanduser(r"~\.config\colab-cli\sessions.json")
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _validate_name(name):
    if not name or name in (".", "..") or not NAME_RE.match(name):
        print(f"非法账号别名: {name!r}（仅允许字母、数字、下划线、点、短横线）")
        sys.exit(1)


def _harden(path):
    """Windows 上用 icacls 收紧权限，只留当前用户。"""
    if os.name != "nt":
        try:
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        except OSError:
            pass
        return
    import subprocess
    user = os.environ.get("USERNAME", "")
    if not user:
        return
    grant = f"{user}:(OI)(CI)F" if os.path.isdir(path) else f"{user}:F"
    subprocess.run(
        ["icacls", path, "/inheritance:r", "/grant:r", grant],
        capture_output=True, text=True,
    )


def _read_current():
    raw = keyring.get_password(SERVICE, USERNAME)
    if not raw:
        return None
    return json.loads(raw)


def _load_saved_all():
    """返回 {别名: dict} 字典，读取失败的项值为 None。"""
    result = {}
    if not os.path.isdir(STORE):
        return result
    for f in sorted(os.listdir(STORE)):
        if not f.endswith(".json"):
            continue
        name = f[:-5]
        p = os.path.join(STORE, f)
        try:
            with open(p, encoding="utf-8") as fh:
                result[name] = json.load(fh)
        except Exception:
            result[name] = None
    return result


def _same_account(a, b):
    """优先用不会过期的 refresh_token 比对，兜底再比对 account 邮箱。"""
    if not a or not b:
        return False
    ra, rb = (a.get("refresh_token") or "").strip(), (b.get("refresh_token") or "").strip()
    if ra and rb:
        return ra == rb
    ea, eb = (a.get("account") or "").strip().lower(), (b.get("account") or "").strip().lower()
    return bool(ea and eb and ea == eb)


def _resolve_email(d, allow_network=True):
    """优先读缓存的 account 字段；若为空且允许联网，再查 userinfo 拿真实邮箱。"""
    if not d:
        return None
    acc = (d.get("account") or "").strip()
    if acc:
        return acc
    if not allow_network:
        return None
    tok = d.get("token")
    if not tok:
        return None
    import urllib.request
    try:
        req = urllib.request.Request(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": "Bearer " + tok},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode()).get("email")
    except Exception:
        return None


def _warn_if_local_sessions():
    """切号或登出前检查本地 sessions.json，提醒别留着旧号的活跃会话。"""
    if not os.path.exists(SESSIONS_FILE):
        return
    try:
        with open(SESSIONS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if data:
            print(f"[提示] 检测到本地 {SESSIONS_FILE} 仍有会话记录；切号前请确保旧号会话已 stop，避免跨号权限冲突。")
    except Exception:
        pass


def cmd_whoami():
    d = _read_current()
    if not d:
        print("当前账号: （未登录）")
        return
    saved = _load_saved_all()
    matched_name = None
    cached_email = None
    for n, sd in saved.items():
        if _same_account(d, sd):
            matched_name = n
            cached_email = (sd.get("account") or "").strip() or None
            break
    email = cached_email or _resolve_email(d, allow_network=True) or "（邮箱未知，access_token 可能已过期）"
    tag = f" [{matched_name}]" if matched_name else " [未保存]"
    print(f"当前账号: {email}{tag}")


def cmd_list():
    saved = _load_saved_all()
    if not saved:
        print("还没有保存过任何账号。先用 save <名字> 存一个。")
        return
    cur = _read_current()
    print("已保存账号：")
    for n, d in saved.items():
        if d is None:
            print(f"  {n:<16} （读取失败）")
            continue
        acc = _resolve_email(d, allow_network=False) or _resolve_email(d, allow_network=True) or "?"
        mark = "  ← 当前活动" if _same_account(cur, d) else ""
        print(f"  {n:<16} {acc}{mark}")


def cmd_save(name):
    _validate_name(name)
    d = _read_current()
    if not d:
        print("当前没有可保存的 token，先跑一次 colab usage 完成登录。")
        sys.exit(1)
    email = _resolve_email(d, allow_network=True)
    if email:
        d["account"] = email
    if not os.path.isdir(STORE):
        os.makedirs(STORE, exist_ok=True)
        _harden(STORE)
    p = os.path.join(STORE, name + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    _harden(p)
    print(f"已保存 {email or '（邮箱未解析）'} -> {p}")


def cmd_use(name):
    _validate_name(name)
    p = os.path.join(STORE, name + ".json")
    if not os.path.exists(p):
        print(f"没有这个账号: {name}（先跑 list 看看有哪些）")
        sys.exit(1)
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    _warn_if_local_sessions()
    keyring.set_password(SERVICE, USERNAME, json.dumps(d))
    email = _resolve_email(d, allow_network=False) or _resolve_email(d, allow_network=True) or name
    print(f"已切到 [{name}] {email}")
    print("验证余额：colab usage（若需走本地代理，用 python cloud/colab_via_proxy.py usage）")


def cmd_logout(force=False):
    cur = _read_current()
    if not cur:
        print("当前 keyring 中本就没有已登录的凭据。")
        return
    saved = _load_saved_all()
    if not force and not any(_same_account(cur, sd) for sd in saved.values() if sd):
        print("⚠ 当前活动账号尚未保存到账号库，为防误删已阻止登出。")
        print("  请先运行 save <名字> 备份，或加 --force 强制登出。")
        sys.exit(1)
    _warn_if_local_sessions()
    try:
        keyring.delete_password(SERVICE, USERNAME)
    except PasswordDeleteError:
        pass
    print("已清除当前 Colab CLI 凭据。")
    print("下一步：运行 colab usage 弹浏览器登录新账号，再运行 python colab_account.py save <名字> 保存。")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1].lower()
    if cmd == "whoami":
        cmd_whoami()
    elif cmd == "list":
        cmd_list()
    elif cmd == "save" and len(sys.argv) >= 3:
        cmd_save(sys.argv[2])
    elif cmd == "use" and len(sys.argv) >= 3:
        cmd_use(sys.argv[2])
    elif cmd == "logout":
        cmd_logout(force="--force" in sys.argv[2:])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
