"""Secure GitHub sync credentials for automatic XGPT updates.

Stores only a personal access token (PAT) in the private data dir with 0600
permissions. The token is never returned by APIs, never logged, never written to
audit payloads, and never embedded in git remote URLs. Git commands receive it
through a temporary GIT_ASKPASS helper script created with 0600 permissions.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
FILENAME = "git-sync.json"
MAX_TOKEN = 4096
MAX_USER = 200


class GitSyncError(ValueError):
    pass


def _path(data_dir: Path) -> Path:
    return data_dir / FILENAME


def _read(data_dir: Path) -> dict[str, Any]:
    path = _path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION:
        return {}
    token = raw.get("token")
    username = raw.get("username")
    out: dict[str, Any] = {"version": SCHEMA_VERSION}
    if isinstance(token, str) and token and len(token) <= MAX_TOKEN:
        out["token"] = token
    if isinstance(username, str) and 0 < len(username) <= MAX_USER:
        out["username"] = username
    out["enabled"] = bool(raw.get("enabled", True))
    return out


def _write(data_dir: Path, payload: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = _path(data_dir)
    encoded = json.dumps({"version": SCHEMA_VERSION, **payload}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    handle = tempfile.NamedTemporaryFile(mode="wb", dir=data_dir, prefix=".git-sync-", delete=False)
    tmp = Path(handle.name)
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        with handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    finally:
        if tmp.exists():
            tmp.unlink()


def validate_token(token: object) -> str:
    if not isinstance(token, str):
        raise GitSyncError("توکن نامعتبر است")
    value = token.strip()
    if not value or len(value) > MAX_TOKEN:
        raise GitSyncError("طول توکن نامعتبر است")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise GitSyncError("توکن کاراکتر نامعتبر دارد")
    return value


def validate_username(username: object) -> str:
    if username is None or username == "":
        return ""
    if not isinstance(username, str):
        raise GitSyncError("نام کاربری نامعتبر است")
    value = username.strip()
    if len(value) > MAX_USER:
        raise GitSyncError("نام کاربری خیلی طولانی است")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise GitSyncError("نام کاربری کاراکتر نامعتبر دارد")
    return value


def status(data_dir: Path) -> dict[str, Any]:
    raw = _read(data_dir)
    token = raw.get("token", "")
    return {
        "configured": bool(token),
        "enabled": bool(raw.get("enabled", True)) if token else False,
        "username": raw.get("username", "") if token else "",
        "token_masked": ("***" + token[-4:]) if isinstance(token, str) and len(token) >= 4 else "",
    }


def save(data_dir: Path, *, token: object, username: object = "", enabled: bool = True) -> dict[str, Any]:
    value = validate_token(token)
    user = validate_username(username)
    _write(data_dir, {"token": value, "username": user, "enabled": bool(enabled)})
    return status(data_dir)


def clear(data_dir: Path) -> dict[str, Any]:
    _path(data_dir).unlink(missing_ok=True)
    return status(data_dir)


@dataclass
class GitAskPass:
    env: dict[str, str]
    script_path: Path | None

    def cleanup(self) -> None:
        if self.script_path is not None:
            try:
                self.script_path.unlink()
            except OSError:
                pass


def git_env(data_dir: Path) -> GitAskPass:
    """Return env vars for non-interactive git auth. Never exposes token in args."""
    raw = _read(data_dir)
    token = raw.get("token")
    if not isinstance(token, str) or not token or not raw.get("enabled", True):
        return GitAskPass(env={}, script_path=None)
    username = raw.get("username") or "x-access-token"
    # AskPass receives prompt as $1; return username or token accordingly.
    script = """#!/data/data/com.termux/files/usr/bin/sh
case "$1" in
  *Username*|*username*) printf '%s' "$XGPT_GIT_USERNAME" ;;
  *) printf '%s' "$XGPT_GIT_TOKEN" ;;
esac
"""
    handle = tempfile.NamedTemporaryFile(mode="w", dir=str(data_dir), prefix=".git-askpass-", delete=False, encoding="utf-8")
    path = Path(handle.name)
    try:
        with handle:
            handle.write(script)
        os.chmod(path, 0o700)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        return GitAskPass(env={}, script_path=None)
    env = {
        "GIT_ASKPASS": str(path),
        "GIT_TERMINAL_PROMPT": "0",
        "XGPT_GIT_TOKEN": token,
        "XGPT_GIT_USERNAME": str(username),
    }
    return GitAskPass(env=env, script_path=path)


def test_connection(data_dir: Path, repo_root: Path, remote: str = "origin", branch: str = "") -> dict[str, Any]:
    """Test remote access safely using git ls-remote. Never returns token."""
    ask = git_env(data_dir)
    try:
        env = dict(os.environ)
        env.update(ask.env)
        cmd = ["git", "ls-remote", "--heads", remote]
        if branch:
            cmd.append(branch)
        proc = subprocess.run(cmd, cwd=str(repo_root), capture_output=True, text=True, timeout=25, env=env, check=False)
        ok = proc.returncode == 0
        # redact output
        out = (proc.stdout or "")[:500]
        err = (proc.stderr or "")[:500]
        for secret in [ask.env.get("XGPT_GIT_TOKEN", ""), ask.env.get("XGPT_GIT_USERNAME", "")]:
            if secret:
                out = out.replace(secret, "***")
                err = err.replace(secret, "***")
        return {
            "ok": ok,
            "returncode": proc.returncode,
            "stdout": out.strip(),
            "stderr": err.strip(),
            "configured": status(data_dir)["configured"],
        }
    finally:
        ask.cleanup()
