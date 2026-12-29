"""Typed, policy-gated workspace tools for XGPT's own codebase.

These are real tools backed by filesystem reads, a bounded literal search, git
and pytest. They are not a second execution engine: every tool is registered as
an ``ActionSpec`` on the existing ``ExecutionGateway`` so the Core policy,
approval, audit and observer paths stay authoritative.

Safety boundaries:
- paths are relative to the project root; ``..``, VCS internals and secret
  files are rejected;
- binary files, oversized reads and unsafe writes are refused;
- writes keep a timestamped backup and are HIGH risk (explicit approval);
- tests run with an argv list, never through a shell.
"""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from xgpt_os.core.policy import ActionSpec, ExecutionGateway
from xgpt_os.device.terminal_intel import PROFILE_IDS as _TERMINAL_PROFILES
from xgpt_os.schemas import RiskLevel
from xgpt_os.security import redact_secrets

MAX_READ_BYTES = 262_144
MAX_WRITE_BYTES = 524_288
MAX_OUTPUT_CHARS = 14_000
MAX_SEARCH_RESULTS = 120
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".idea",
        ".gradle",
    }
)
_SECRET_NAMES = re.compile(
    r"(^\.env|\.env$|\.pem$|\.key$|id_rsa|id_ed25519|pairing-code|cookies?\.txt|"
    r"\.sqlite3?$|\.db$|credentials|secret)",
    re.IGNORECASE,
)
_TEST_TARGET = re.compile(r"^[A-Za-z0-9_./\-]{1,160}$")

# Bounded per-mission change baseline used for autonomous diff/rollback. Secret
# and generated directories are excluded so a rollback can never touch them.
BASELINE_MAX_FILES = 4_000
BASELINE_MAX_FILE_BYTES = 1_048_576
BASELINE_MAX_TOTAL_BYTES = 32_000_000
BASELINE_MAX_DIFF_CHARS = 16_000
BASELINE_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".idea",
        ".gradle",
    }
)

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "workspace.file.read": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path inside the project"},
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_READ_BYTES},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["read project files"],
        "category": "file",
    },
    "repository.file.read": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path inside the canonical repository checkout",
                },
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_READ_BYTES},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["read repository source files through the read-only gateway action"],
        "category": "file",
    },
    "repository.file.list": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative directory inside the canonical repository checkout (default .)",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["list repository source files through the read-only gateway action"],
        "category": "file",
    },
    "repository.code.search": {
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 200},
                "include": {
                    "type": "string",
                    "description": "Glob such as *.py or *.tsx",
                    "maxLength": 80,
                },
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SEARCH_RESULTS,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["search repository source files through the read-only gateway action"],
        "category": "search",
    },
    "workspace.file.list": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative directory (default .)"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["list project files"],
        "category": "file",
    },
    "workspace.code.search": {
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 200},
                "include": {"type": "string", "description": "Glob such as *.py"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["read project files"],
        "category": "search",
    },
    "workspace.git.status": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 8_000,
        "permissions": ["read git metadata"],
        "category": "git",
    },
    "workspace.file.diff": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative file or directory path inside the project",
                },
                "staged": {
                    "type": "boolean",
                    "default": False,
                    "description": "Diff the index against HEAD instead of the working tree",
                },
                "context_lines": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 10,
                    "default": 3,
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["read git metadata"],
        "category": "git",
    },
    "workspace.test.run": {
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Optional tests/ path or file"},
                "timeout_ms": {"type": "integer", "minimum": 5_000, "maximum": 180_000},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 180_000,
        "permissions": ["execute the project test suite"],
        "category": "test",
    },
    "workspace.file.write": {
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string", "maxLength": MAX_WRITE_BYTES},
                "expected_sha256": {"type": "string", "minLength": 64, "maxLength": 64},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["write a project file with a timestamped backup"],
        "category": "file",
    },
    "workspace.frontend.build": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 240_000,
        "permissions": ["rebuild the dashboard bundle with the project's own build script"],
        "category": "file",
    },
    # ------------------------------------------------------- device / Termux:API
    "termux.toast": {
        "parameters": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "minLength": 1, "maxLength": 200},
                "short": {"type": "boolean", "default": True},
            },
            "required": ["message"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["show a short Android toast"],
        "category": "device",
    },
    "termux.vibrate": {
        "parameters": {
            "type": "object",
            "properties": {
                "duration_ms": {"type": "integer", "minimum": 50, "maximum": 2500, "default": 250},
                "force": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["vibrate the device briefly"],
        "category": "device",
    },
    "termux.tts.speak": {
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 600},
                "language": {"type": "string", "enum": ["fa", "en"], "default": "fa"},
                "rate": {"type": "number", "minimum": 0.5, "maximum": 2.0, "default": 1.0},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "timeout_ms": 15_000,
        "permissions": ["speak text with the Android speech engine"],
        "category": "device",
    },
    "termux.notification": {
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                "content": {"type": "string", "minLength": 1, "maxLength": 500},
                "notification_id": {"type": "string", "maxLength": 40, "default": "xgpt-os"},
                "priority": {
                    "type": "string",
                    "enum": ["high", "default", "low", "min", "max"],
                    "default": "default",
                },
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["post a local Android notification"],
        "category": "device",
    },
    "termux.torch": {
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}},
            "required": ["enabled"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["toggle the camera torch"],
        "category": "device",
    },
    "termux.wake_lock": {
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}},
            "required": ["enabled"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["toggle the Termux wake lock"],
        "category": "device",
    },
    "termux.clipboard.set": {
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 8192}},
            "required": ["text"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["write to the Android clipboard"],
        "category": "device",
    },
    "termux.clipboard.get": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 5_000,
        "permissions": ["read the Android clipboard behind a one-time approval"],
        "category": "device",
    },
    # ------------------------------------------------------------ shell (opt-in)
    "termux.shell.exec": {
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "minLength": 1, "maxLength": 8192},
                "cwd": {"type": "string", "maxLength": 256},
                "timeout_ms": {"type": "integer", "minimum": 500, "maximum": 30000, "default": 8000},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
        "timeout_ms": 30_000,
        "permissions": ["run a classified shell command inside the XGPT workspace"],
        "category": "shell",
    },
    "termux.shell.classify": {
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string", "minLength": 1, "maxLength": 8192}},
            "required": ["command"],
            "additionalProperties": False,
        },
        "timeout_ms": 3_000,
        "permissions": ["read the policy risk of a shell command"],
        "category": "shell",
    },
    "termux.shell.history": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 3_000,
        "permissions": ["read the XGPT shell history"],
        "category": "shell",
    },
    # ----------------------------------------------------------- terminal profile
    "terminal.profile.preview": {
        "parameters": {
            "type": "object",
            "properties": {"profile": {"type": "string", "enum": _TERMINAL_PROFILES}},
            "required": ["profile"],
            "additionalProperties": False,
        },
        "timeout_ms": 5_000,
        "permissions": ["preview a terminal profile without writing files"],
        "category": "terminal",
    },
    "terminal.profile.apply": {
        "parameters": {
            "type": "object",
            "properties": {"profile": {"type": "string", "enum": _TERMINAL_PROFILES}},
            "required": ["profile"],
            "additionalProperties": False,
        },
        "timeout_ms": 10_000,
        "permissions": ["apply a terminal profile with automatic rollback"],
        "category": "terminal",
    },
    "terminal.profile.optimize": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 10_000,
        "permissions": ["regenerate the active terminal profile with a Starship guard"],
        "category": "terminal",
    },
    "terminal.profile.rollback": {
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "timeout_ms": 10_000,
        "permissions": ["restore the last terminal rc backup"],
        "category": "terminal",
    },
    # ------------------------------------------------------------------ memory
    "memory.save": {
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 160},
                "content": {"type": "string", "minLength": 1, "maxLength": 12000},
                "category": {"type": "string", "maxLength": 60, "default": "note"},
                "tags": {"type": "array", "items": {"type": "string", "maxLength": 60}},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.8},
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["persist a memory behind a one-time approval"],
        "category": "memory",
    },
    "memory.update": {
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "patch": {"type": "object"},
            },
            "required": ["memory_id"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["update a memory behind a one-time approval"],
        "category": "memory",
    },
    "memory.delete": {
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "hard": {"type": "boolean", "default": False},
            },
            "required": ["memory_id"],
            "additionalProperties": False,
        },
        "timeout_ms": 8_000,
        "permissions": ["delete a memory behind a one-time approval"],
        "category": "memory",
    },
}


def _validate_read(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"path", "max_bytes"}):
        raise ValueError("Unexpected parameters for workspace.file.read")
    path = params.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    max_bytes = params.get("max_bytes", MAX_READ_BYTES)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_READ_BYTES:
        raise ValueError(f"max_bytes must be between 1 and {MAX_READ_BYTES}")
    return {"path": path.strip(), "max_bytes": max_bytes}


def _validate_list(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"path", "limit"}):
        raise ValueError("Unexpected parameters for workspace.file.list")
    path = params.get("path", ".")
    if not isinstance(path, str) or not path or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    limit = params.get("limit", 200)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    return {"path": path, "limit": limit}


def _validate_search(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"query", "include", "max_results"}
    if not isinstance(params, dict) or not set(params).issubset(allowed):
        raise ValueError("Unexpected parameters for workspace.code.search")
    query = params.get("query")
    if not isinstance(query, str) or not 2 <= len(query) <= 200:
        raise ValueError("query must be 2–200 characters")
    include = params.get("include", "*")
    if not isinstance(include, str) or not 1 <= len(include) <= 80:
        raise ValueError("include must be a glob of 1–80 characters")
    max_results = params.get("max_results", 50)
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not 1 <= max_results <= MAX_SEARCH_RESULTS
    ):
        raise ValueError(f"max_results must be between 1 and {MAX_SEARCH_RESULTS}")
    return {"query": query, "include": include, "max_results": max_results}


def _validate_git(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or params:
        raise ValueError("No parameters are accepted for workspace.git.status")
    return {}


def _validate_diff(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset(
        {"path", "staged", "context_lines"}
    ):
        raise ValueError("Unexpected parameters for workspace.file.diff")
    path = params.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    staged = params.get("staged", False)
    if not isinstance(staged, bool):
        raise ValueError("staged must be a boolean")
    context_lines = params.get("context_lines", 3)
    if (
        isinstance(context_lines, bool)
        or not isinstance(context_lines, int)
        or not 0 <= context_lines <= 10
    ):
        raise ValueError("context_lines must be between 0 and 10")
    return {
        "path": path.strip().replace("\\", "/"),
        "staged": staged,
        "context_lines": context_lines,
    }


def _validate_frontend_build(params: dict[str, Any]) -> dict[str, Any]:
    # Deliberately parameterless: the owner approves a rebuild, never an
    # arbitrary command line or a free-form build target.
    if not isinstance(params, dict) or params:
        raise ValueError("workspace.frontend.build takes no parameters")
    return {}


def _validate_test(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset({"target", "timeout_ms"}):
        raise ValueError("Unexpected parameters for workspace.test.run")
    target = params.get("target")
    if target is not None:
        if not isinstance(target, str) or not _TEST_TARGET.match(target):
            raise ValueError("target must be a safe relative tests/ path")
        if not target.startswith("tests/"):
            raise ValueError("target must stay inside tests/")
    timeout_ms = params.get("timeout_ms", 120_000)
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or not 5_000 <= timeout_ms <= 180_000
    ):
        raise ValueError("timeout_ms must be between 5000 and 180000")
    return {"target": target, "timeout_ms": timeout_ms}


def _validate_write(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"path", "content", "expected_sha256"}
    if not isinstance(params, dict) or not set(params).issubset(allowed):
        raise ValueError("Unexpected parameters for workspace.file.write")
    path = params.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 400:
        raise ValueError("path must be a non-empty relative path")
    content = params.get("content")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError(f"content must be UTF-8 text up to {MAX_WRITE_BYTES} bytes")
    expected = params.get("expected_sha256")
    if expected is not None and (
        not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)
    ):
        raise ValueError("expected_sha256 must be a lowercase SHA-256 hex digest")
    return {"path": path.strip(), "content": content, "expected_sha256": expected}


class WorkspaceAccessError(PermissionError):
    """A typed filesystem permission refusal (never carries host paths)."""


class WorkspaceIOError(RuntimeError):
    """A typed filesystem failure (never carries host paths)."""


def _resolve_relative(root: Path, relative: str) -> Path:
    """Resolve one user-supplied relative path under ``root`` safely.

    Shared by the user-workspace tools and the read-only repository reader so
    traversal, secret-file, VCS/build directory and symlink-escape rules can
    never drift between the two roots.
    """

    text = str(relative).strip().replace("\\", "/")
    if not text or text.startswith("/") or "\x00" in text:
        raise ValueError("path must be a relative path inside the project")
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if not parts:
        # "." / "./" name the root itself (the workspace listing default).
        return Path(root).resolve()
    if any(part == ".." for part in parts):
        raise ValueError("path traversal is not allowed")
    if any(part in SKIP_DIRS for part in parts):
        raise ValueError("this directory is excluded from workspace tools")
    if any(_SECRET_NAMES.search(part) for part in parts):
        raise ValueError("secret and database files are excluded from workspace tools")
    resolved = (root / Path(*parts)).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("path escapes the project root")
    return resolved


def _read_text_file(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_relative(root, params["path"])
    if not path.is_file():
        raise ValueError("file does not exist")
    try:
        size = path.stat().st_size
        data = path.read_bytes()[: params["max_bytes"]]
    except PermissionError:
        raise WorkspaceAccessError("file is not readable") from None
    except OSError:
        raise WorkspaceIOError("file could not be read") from None
    text = WorkspaceTools._text(data)
    if text is None:
        raise ValueError("binary files cannot be read as text")
    return {
        "path": str(path.relative_to(root)),
        "bytes": size,
        "truncated": size > len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "content": text[:MAX_OUTPUT_CHARS],
    }


def _list_directory(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_relative(root, params["path"])
    if not path.is_dir():
        raise ValueError("directory does not exist")
    entries: list[dict[str, Any]] = []
    for child in sorted(path.iterdir(), key=lambda item: item.name.lower()):
        if child.name in SKIP_DIRS or _SECRET_NAMES.search(child.name):
            continue
        try:
            resolved_child = child.resolve(strict=True)
            if resolved_child != root and root not in resolved_child.parents:
                # A symlink pointing outside the workspace/repository is
                # never listed as an accessible entry.
                continue
            stat = resolved_child.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "type": "dir" if resolved_child.is_dir() else "file",
                "bytes": stat.st_size if resolved_child.is_file() else None,
            }
        )
        if len(entries) >= params["limit"]:
            break
    return {
        "path": str(path.relative_to(root)) if path != root else ".",
        "entries": entries,
        "truncated": len(entries) >= params["limit"],
    }


def _search_files(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    needle = params["query"]
    include = params["include"]
    results: list[dict[str, Any]] = []
    scanned = 0
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in SKIP_DIRS and not _SECRET_NAMES.search(name)
        )
        for name in sorted(filenames):
            if not fnmatch.fnmatch(name, include) or _SECRET_NAMES.search(name):
                continue
            file_path = Path(current) / name
            try:
                resolved = file_path.resolve(strict=True)
                if resolved != root and root not in resolved.parents:
                    # Never follow a symlink out of the confined root.
                    continue
                if resolved.stat().st_size > MAX_READ_BYTES:
                    continue
                text = resolved.read_text(encoding="utf-8", errors="strict")
            except (OSError, UnicodeDecodeError):
                continue
            scanned += 1
            for number, line in enumerate(text.splitlines(), start=1):
                if needle in line:
                    results.append(
                        {
                            "path": str(file_path.relative_to(root)),
                            "line": number,
                            "text": line.strip()[:240],
                        }
                    )
                    if len(results) >= params["max_results"]:
                        return {
                            "query": needle,
                            "results": results,
                            "scanned_files": scanned,
                            "truncated": True,
                        }
    return {
        "query": needle,
        "results": results,
        "scanned_files": scanned,
        "truncated": False,
    }


class RepositoryReader:
    """Read-only, repository-scoped source reader behind the gateway.

    The canonical user workspace intentionally lives in ``data_dir`` and is
    never the source checkout. Repository self-inspection still needs
    truthful, bounded read/list/search of the checked-out source; this separate
    reader is registered as LOW-risk typed actions on the same ExecutionGateway
    so access is validated, audited and confined to ``project_root`` without
    widening the user-workspace file tools.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def read(self, params: dict[str, Any]) -> dict[str, Any]:
        return _read_text_file(self.root, params)

    def list(self, params: dict[str, Any]) -> dict[str, Any]:
        return _list_directory(self.root, params)

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        return _search_files(self.root, params)

    def register(self, gateway: ExecutionGateway) -> None:
        gateway.register(
            ActionSpec(
                id="repository.file.read",
                description=(
                    "خواندن فقط‌خواندنی یک فایل متنی از مخزن کانونی XGPT "
                    "(محدود به ریشهٔ مخزن و فیلترهای امنیتی مسیر)"
                ),
                risk=RiskLevel.LOW,
                validate=_validate_read,
                handler=self.read,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="repository.file.list",
                description=(
                    "فهرست کردن پوشه‌های مخزن کانونی XGPT (فقط‌خواندنی، با فیلتر "
                    "فایل‌ها و پوشه‌های حساس)"
                ),
                risk=RiskLevel.LOW,
                validate=_validate_list,
                handler=self.list,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="repository.code.search",
                description=(
                    "جستجوی متنی در سورس مخزن کانونی XGPT (فقط‌خواندنی، محدود به "
                    "اندازه و تعداد نتیجه)"
                ),
                risk=RiskLevel.LOW,
                validate=_validate_search,
                handler=self.search,
                model_callable=True,
            )
        )


class WorkspaceTools:
    def __init__(
        self,
        root: Path,
        data_dir: Path,
        *,
        project_root: Path | None = None,
    ):
        self.root = Path(root).resolve()
        # Project-scoped build/test/delegation must target the canonical source
        # checkout when the live workspace lives in a separate private folder.
        # Without an explicit project_root (unit tests), it defaults to root.
        self.project_root = (
            Path(project_root).resolve() if project_root is not None else self.root
        )
        self.data_dir = Path(data_dir)
        self.backups = self.data_dir / "workspace-backups"
        # Optional ModelRouter (wired by app.py) so OpenCode delegation uses the
        # same verified tool-capable model choice as the rest of Core instead
        # of a hard-coded provider. Tests may construct without it.
        self.model_router: Any = None
        self._delegate_lock = threading.Lock()
        self._active_delegates: dict[str, set[subprocess.Popen[bytes]]] = {}
        self.baselines_dir = self.data_dir / "mission-baselines"
        self._baseline_lock = threading.Lock()

    def set_model_router(self, router: Any) -> None:
        self.model_router = router

    def __del__(self) -> None:  # pragma: no cover - interpreter shutdown only
        try:
            self.cancel_all_delegates()
        except Exception:
            pass

    # ------------------------------------------------------------------ safety
    def _resolve(self, relative: str) -> Path:
        return _resolve_relative(self.root, relative)

    @staticmethod
    def _text(data: bytes) -> str | None:
        if b"\x00" in data:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None

    # ------------------------------------------------------------------- tools
    def read(self, params: dict[str, Any]) -> dict[str, Any]:
        return _read_text_file(self.root, params)

    def list(self, params: dict[str, Any]) -> dict[str, Any]:
        return _list_directory(self.root, params)

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        return _search_files(self.root, params)

    def git_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        status = self._git(["status", "--short", "--branch"])
        log = self._git(["log", "--oneline", "-5"])
        lines = status["stdout"].strip().splitlines()
        return {
            "root": str(self.root),
            "branch_status": status["stdout"].strip(),
            "recent_commits": log["stdout"].strip().splitlines(),
            "clean": len(lines) <= 1 if lines else None,
            "exit_code": status["exit_code"],
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def file_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        """Unified diff for one relative path — bounded and secret-scrubbed.

        The review primitive for step 11 of the engineering loop ("inspect the
        actual diff"): working tree vs index by default, index vs HEAD with
        ``staged``. Read-only and LOW risk. Paths go through the same
        ``_resolve`` gate as reads (no traversal, no VCS internals, no secret
        file names), and the output passes through the canonical
        ``security.redact_secrets`` before it can reach a model or a log —
        a diff is exactly where a freshly-added credential would surface.
        """

        relative = params["path"]
        resolved = self._resolve(relative)
        if not resolved.exists():
            raise ValueError("path does not exist in the working tree")
        started = time.monotonic()
        args = ["diff", "--no-color", "--no-ext-diff", f"-U{params['context_lines']}"]
        if params["staged"]:
            args.append("--cached")
        # "--" stops git from treating a leading "-" in the path as an option.
        args += ["--", relative]
        result = self._git(args)
        raw = result["stdout"]
        added = sum(
            1 for line in raw.splitlines() if line.startswith("+") and not line.startswith("+++")
        )
        removed = sum(
            1 for line in raw.splitlines() if line.startswith("-") and not line.startswith("---")
        )
        stderr = result["stderr"]
        return {
            "ok": result["exit_code"] == 0,
            "exit_code": result["exit_code"],
            "path": relative,
            "staged": bool(params["staged"]),
            "changed": bool(raw.strip()),
            "lines_added": added,
            "lines_removed": removed,
            "diff": redact_secrets(raw),
            "truncated": len(raw) >= MAX_OUTPUT_CHARS,
            "error": stderr.strip()[:300] or None,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def _git(self, args: list[str]) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=6.0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"exit_code": 124, "stdout": "", "stderr": str(exc)[:300]}
        return {
            "exit_code": int(completed.returncode),
            "stdout": (completed.stdout or "")[:MAX_OUTPUT_CHARS],
            "stderr": (completed.stderr or "")[:2_000],
        }

    def run_tests(self, params: dict[str, Any]) -> dict[str, Any]:
        core = self.project_root / "Core"
        python = core / ".venv" / "bin" / "python"
        executable = str(python) if python.exists() else "python"
        argv = [executable, "-m", "pytest", "-o", "addopts=", "-p", "no:warnings", "-q"]
        if params.get("target"):
            argv.append(params["target"])
        started = time.monotonic()
        try:
            completed = subprocess.run(
                argv,
                cwd=str(core),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=params["timeout_ms"] / 1000.0,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "timed_out": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stdout": (exc.stdout or "")[:MAX_OUTPUT_CHARS]
                if isinstance(exc.stdout, str)
                else "",
                "stderr": "pytest timed out",
            }
        except OSError as exc:
            return {"ok": False, "timed_out": False, "stderr": str(exc)[:300]}
        output = ((completed.stdout or "") + (completed.stderr or ""))[:MAX_OUTPUT_CHARS]
        tail = output.strip().splitlines()[-1] if output.strip() else ""
        return {
            "ok": completed.returncode == 0,
            "exit_code": int(completed.returncode),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "summary": tail[:200],
            "output": output,
            "timed_out": False,
        }

    def build_frontend(self, params: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the dashboard bundle with the project's own ``npm run build``.

        A real capability, not a convenience: after any source change the owner
        can ask XGPT to rebuild the dashboard and see the same evidence the
        release flow uses (exit code, duration, emitted assets). The build runs
        as an argv list with a fixed working directory, so the model can never
        turn it into a shell.
        """

        _validate_frontend_build(params)
        frontend = self.project_root / "Core" / "frontend"
        manifest = frontend / "package.json"
        if not manifest.is_file():
            raise ValueError("Core/frontend/package.json is missing")
        npm = shutil.which("npm")
        if not npm:
            return {
                "ok": False,
                "exit_code": 127,
                "summary": "npm not found on PATH",
                "output": "",
                "timed_out": False,
            }
        started = time.monotonic()
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"NODE_OPTIONS"}
        }
        env["CI"] = "1"
        env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
        try:
            completed = subprocess.run(
                [npm, "run", "build"],
                cwd=str(frontend),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=230.0,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "timed_out": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "summary": "build timed out after 230s",
                "output": "",
            }
        except OSError as exc:
            return {
                "ok": False,
                "timed_out": False,
                "summary": f"cannot start npm: {exc}"[:200],
                "output": "",
            }
        output = ((completed.stdout or "") + (completed.stderr or ""))[:MAX_OUTPUT_CHARS]
        lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
        assets_dir = frontend / "dist" / "assets"
        assets = (
            sorted(path.name for path in assets_dir.iterdir() if path.is_file())
            if assets_dir.is_dir()
            else []
        )
        return {
            "ok": completed.returncode == 0,
            "exit_code": int(completed.returncode),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "summary": (lines[-1] if lines else "no build output")[:200],
            "assets": assets[:20],
            "dist_index": (frontend / "dist" / "index.html").is_file(),
            "output": output,
            "timed_out": False,
        }

    def _select_delegate_route(self) -> Any:
        """Select a verified tool-capable route through the canonical router."""

        router = self.model_router
        if router is None:
            return None
        try:
            candidates = router.candidates("code", needs=frozenset({"tools"}))
            if not candidates:
                candidates = router.candidates("chat", needs=frozenset({"tools"}))
        except Exception:
            return None
        for route in candidates:
            provider_id = str(getattr(route, "provider_id", ""))
            if provider_id in {"opencode-bridge"}:
                # Never route delegation back into the OpenCode bridge.
                continue
            descriptor = getattr(route, "descriptor", None)
            if descriptor is None:
                continue
            if not (
                getattr(descriptor, "supports_tools", False)
                or getattr(descriptor, "verified", {}).get("tools") is True
            ):
                continue
            config = getattr(route, "config", None)
            if config is None or not getattr(config, "api_key", None):
                continue
            base_url = str(getattr(config, "base_url", "") or "")
            host = (urlsplit(base_url).hostname or "").lower()
            if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
                continue
            return route
        return None

    def _register_delegate(
        self, mission_id: str, process: subprocess.Popen[bytes]
    ) -> None:
        with self._delegate_lock:
            self._active_delegates.setdefault(mission_id, set()).add(process)

    def _unregister_delegate(
        self, mission_id: str, process: subprocess.Popen[bytes]
    ) -> None:
        with self._delegate_lock:
            active = self._active_delegates.get(mission_id)
            if active is not None:
                active.discard(process)
                if not active:
                    self._active_delegates.pop(mission_id, None)

    @staticmethod
    def _kill_process_group(process: subprocess.Popen[bytes]) -> None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    process.send_signal(sig)
                except (ProcessLookupError, OSError):
                    pass
            try:
                process.wait(timeout=0.5 if sig == signal.SIGTERM else 2.0)
                if sig == signal.SIGTERM:
                    continue
                break
            except subprocess.TimeoutExpired:
                continue

    def cancel_mission(self, mission_id: str) -> bool:
        """Kill the OpenCode process group owned by this mission, if any."""

        with self._delegate_lock:
            processes = list(self._active_delegates.get(mission_id, ()))
        for process in processes:
            if process.poll() is None:
                self._kill_process_group(process)
        return bool(processes)

    def cancel_all_delegates(self) -> int:
        with self._delegate_lock:
            processes = [
                process
                for group in self._active_delegates.values()
                for process in group
            ]
        for process in processes:
            if process.poll() is None:
                self._kill_process_group(process)
        return len(processes)

    def delegate(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run one non-interactive, least-privilege OpenCode turn.

        OpenCode is the engineering environment for XGPT itself. The turn runs
        inside this project with an isolated config and explicit permission
        rules, in its own process group with CPU/file-size limits and a
        bounded timeout. Always HIGH risk, so every capability set is shown
        to the owner in the approval before anything executes.
        """

        from xgpt_os.device.shell import current_mission_id

        cleaned = _validate_opencode(params)
        binary = shutil.which("opencode")
        if not binary:
            return {
                "ok": False,
                "exit_code": 127,
                "summary": "opencode is not installed on PATH",
                "text": "",
            }
        mission_id = current_mission_id() or ""
        started = time.monotonic()
        config_root: Path | None = None
        process: subprocess.Popen[bytes] | None = None
        try:
            route = self._select_delegate_route()
            config_root, delegate_env, model, _config_path = _delegate_config(
                self.data_dir,
                permissions=cleaned["permissions"],
                route=route,
            )
            argv = [binary, "run", "--standalone", "--format", "json", "--auto"]
            if cleaned.get("agent"):
                argv += ["--agent", cleaned["agent"]]
            argv += ["--model", model, cleaned["prompt"]]
            timeout_s = cleaned["timeout_ms"] / 1000.0
            stdout_path = config_root / "stdout.jsonl"
            stderr_path = config_root / "stderr.log"
            timed_out = False
            with stdout_path.open("wb") as out_file, stderr_path.open("wb") as err_file:
                process = subprocess.Popen(
                    argv,
                    cwd=str(self.project_root),
                    stdin=subprocess.DEVNULL,
                    stdout=out_file,
                    stderr=err_file,
                    env=delegate_env,
                    start_new_session=True,
                    preexec_fn=_delegate_preexec(int(timeout_s) + 5),
                )
                self._register_delegate(mission_id, process)
                try:
                    process.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    self._kill_process_group(process)
            try:
                raw_out = stdout_path.read_bytes()[: MAX_OUTPUT_CHARS * 4]
                raw_err = stderr_path.read_bytes()[: MAX_OUTPUT_CHARS * 4]
            except OSError:
                raw_out = b""
                raw_err = b""
            raw = raw_out.decode("utf-8", errors="replace")
            err_text = raw_err.decode("utf-8", errors="replace")
            text = redact_secrets(_opencode_text(raw))[:MAX_OUTPUT_CHARS]
            err_text = redact_secrets(err_text)[-1_000:]
            duration_ms = int((time.monotonic() - started) * 1000)
            common = {
                "duration_ms": duration_ms,
                "permissions": list(cleaned["permissions"]),
                "model": model,
                "workspace": str(self.project_root),
                "exit_code": process.returncode if process is not None else None,
            }
            if timed_out:
                return {
                    **common,
                    "ok": False,
                    "timed_out": True,
                    "text": text[:MAX_OUTPUT_CHARS],
                    "summary": "OpenCode timed out",
                }
            return {
                **common,
                "ok": bool(process is not None and process.returncode == 0),
                "timed_out": False,
                "text": text[:MAX_OUTPUT_CHARS],
                "stderr": err_text[-1_000:],
                "summary": redact_secrets(
                    text.strip().splitlines()[-1]
                    if text.strip()
                    else "no output"
                )[:200],
            }
        except OSError as exc:
            return {
                "ok": False,
                "exit_code": None,
                "timed_out": False,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "permissions": list(cleaned["permissions"]),
                "summary": str(exc)[:200],
                "text": "",
            }
        finally:
            if process is not None:
                self._unregister_delegate(mission_id, process)
            if config_root is not None:
                shutil.rmtree(config_root, ignore_errors=True)

    # ------------------------------------------------- change baseline/rollback
    def _scope_root(self, scope: str) -> tuple[str, Path]:
        if scope == "project":
            if self.project_root == self.root:
                return "workspace", self.root
            return "project", self.project_root
        return "workspace", self.root

    def _baseline_root(self, mission_id: str, scope: str = "project") -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(mission_id))[:96] or "mission"
        normalized, _root = self._scope_root(scope)
        return self.baselines_dir / safe / normalized

    @staticmethod
    def _walk_relevant_files(root: Path) -> list[tuple[str, Path]]:
        """List project files that tools may change, excluding secrets/builds."""

        found: list[tuple[str, Path]] = []
        for current, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in BASELINE_SKIP_DIRS
                and not _SECRET_NAMES.search(name)
                and not (Path(current) / name).is_symlink()
            )
            for name in sorted(filenames):
                if _SECRET_NAMES.search(name):
                    continue
                path = Path(current) / name
                if path.is_symlink():
                    continue
                try:
                    resolved = path.resolve(strict=True)
                    if resolved != root and root not in resolved.parents:
                        continue
                    if not resolved.is_file():
                        continue
                except OSError:
                    continue
                try:
                    rel = path.relative_to(root).as_posix()
                except ValueError:
                    continue
                found.append((rel, path))
                if len(found) >= BASELINE_MAX_FILES:
                    return found
        return found

    def begin_baseline(self, mission_id: str, scope: str = "project") -> dict[str, Any]:
        """Persist a bounded content snapshot before mission-side mutations.

        Only source-like files up to 1 MiB are copied; the manifest still
        records hashes for all scanned files so added/modified/deleted files
        are reported even when a large file's content could not be backed up.
        """

        if not mission_id:
            return {"ok": False, "status": "missing_mission"}
        normalized, root_path = self._scope_root(scope)
        root = self._baseline_root(mission_id, normalized)
        with self._baseline_lock:
            if (root / "manifest.json").is_file():
                return {"ok": True, "status": "already_captured", "mission_id": mission_id, "scope": normalized}
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            files_dir = root / "files"
            files_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            manifest: dict[str, Any] = {
                "mission_id": mission_id,
                "scope": normalized,
                "root": str(root_path),
                "created_at": datetime.now(UTC).isoformat(),
                "files": {},
                "truncated_files": 0,
                "backed_up_bytes": 0,
            }
            total = 0
            for rel, path in self._walk_relevant_files(root_path):
                try:
                    size = path.stat().st_size
                    if size <= BASELINE_MAX_FILE_BYTES:
                        data = path.read_bytes()
                        digest = hashlib.sha256(data).hexdigest()
                    else:
                        data = None
                        hasher = hashlib.sha256()
                        with path.open("rb") as handle:
                            for chunk in iter(lambda: handle.read(65536), b""):
                                hasher.update(chunk)
                        digest = hasher.hexdigest()
                except OSError:
                    continue
                entry: dict[str, Any] = {"sha256": digest, "size": size, "backed_up": False}
                if data is not None and total + size <= BASELINE_MAX_TOTAL_BYTES:
                    destination = files_dir / rel
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        destination.write_bytes(data)
                        os.chmod(destination, 0o600)
                        entry["backed_up"] = True
                        total += len(data)
                    except OSError:
                        pass
                elif size > BASELINE_MAX_FILE_BYTES:
                    manifest["truncated_files"] += 1
                manifest["files"][rel] = entry
            manifest["backed_up_bytes"] = total
            tmp = root / "manifest.json.tmp"
            tmp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, root / "manifest.json")
            return {
                "ok": True,
                "status": "captured",
                "mission_id": mission_id,
                "scope": normalized,
                "files": len(manifest["files"]),
                "backed_up_bytes": total,
            }

    def _load_baseline(self, mission_id: str, scope: str = "project") -> dict[str, Any] | None:
        normalized, root_path = self._scope_root(scope)
        root = self._baseline_root(mission_id, normalized)
        manifest_path = root / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
            return None
        if str(data.get("root") or "") != str(root_path):
            return None
        return data

    def _current_manifest(self, root: Path | None = None) -> dict[str, str]:
        target = root or self.root
        current: dict[str, str] = {}
        for rel, path in self._walk_relevant_files(target):
            try:
                hasher = hashlib.sha256()
                with path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        hasher.update(chunk)
                current[rel] = hasher.hexdigest()
            except OSError:
                continue
        return current

    def change_summary(
        self, mission_id: str, *, include_diff: bool = True, scope: str = "project"
    ) -> dict[str, Any]:
        """Compare the workspace/project against the mission baseline, bounded."""

        normalized, root_path = self._scope_root(scope)
        baseline = self._load_baseline(mission_id, normalized)
        if baseline is None:
            return {
                "available": False,
                "mission_id": mission_id,
                "scope": normalized,
                "changed_files": [],
                "diff": "",
                "status": "no_baseline",
            }
        base_files = baseline["files"]
        current = self._current_manifest(root_path)
        changed: list[dict[str, Any]] = []
        diff_parts: list[str] = []
        diff_chars = 0
        files_dir = self._baseline_root(mission_id, normalized) / "files"
        for rel in sorted(set(base_files) | set(current)):
            before = base_files.get(rel)
            after_hash = current.get(rel)
            if before is None:
                status = "added"
            elif after_hash is None:
                status = "deleted"
            elif before.get("sha256") != after_hash:
                status = "modified"
            else:
                continue
            entry: dict[str, Any] = {"path": rel, "status": status}
            additions = 0
            deletions = 0
            if include_diff and len(diff_parts) < 40 and diff_chars < BASELINE_MAX_DIFF_CHARS:
                old_text = ""
                new_text = ""
                if before is not None and before.get("backed_up"):
                    try:
                        old_text = (files_dir / rel).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        old_text = ""
                if status != "deleted":
                    try:
                        raw = (root_path / rel).read_bytes()
                        if len(raw) <= BASELINE_MAX_FILE_BYTES and b"\x00" not in raw:
                            new_text = raw.decode("utf-8", errors="replace")
                    except OSError:
                        new_text = ""
                if old_text or new_text:
                    lines = list(
                        difflib.unified_diff(
                            old_text.splitlines(),
                            new_text.splitlines(),
                            fromfile=f"a/{rel}",
                            tofile=f"b/{rel}",
                            n=2,
                            lineterm="",
                        )
                    )
                    for line in lines:
                        if line.startswith("+") and not line.startswith("+++"):
                            additions += 1
                        elif line.startswith("-") and not line.startswith("---"):
                            deletions += 1
                    prefix = ""
                    if before is not None and not before.get("backed_up"):
                        prefix = "(baseline content unavailable; hash comparison only)\n"
                    chunk = prefix + "\n".join(lines)
                    budget = BASELINE_MAX_DIFF_CHARS - diff_chars
                    if len(chunk) > budget:
                        chunk = chunk[: max(0, budget - 1)] + "…"
                    if chunk:
                        diff_parts.append(chunk)
                        diff_chars += len(chunk)
            entry["additions"] = additions
            entry["deletions"] = deletions
            changed.append(entry)
            if len(changed) >= 200:
                break
        return {
            "available": True,
            "mission_id": mission_id,
            "scope": normalized,
            "status": "changed" if changed else "unchanged",
            "changed_files": changed,
            "count": len(changed),
            "diff": redact_secrets("\n".join(diff_parts))[:BASELINE_MAX_DIFF_CHARS],
            "truncated": len(changed) >= 200,
        }

    def rollback_baseline(self, mission_id: str, scope: str = "project") -> dict[str, Any]:
        """Restore only files changed after this mission's baseline snapshot."""

        normalized, root_path = self._scope_root(scope)
        baseline = self._load_baseline(mission_id, normalized)
        if baseline is None:
            return {"ok": False, "status": "no_baseline", "mission_id": mission_id, "scope": normalized}
        base_files = baseline["files"]
        current = self._current_manifest(root_path)
        files_dir = self._baseline_root(mission_id, normalized) / "files"
        restored: list[str] = []
        removed: list[str] = []
        failed: list[dict[str, str]] = []
        changed_count = 0
        with self._baseline_lock:
            for rel in sorted(set(base_files) | set(current)):
                before = base_files.get(rel)
                after_hash = current.get(rel)
                if before is None:
                    changed_count += 1
                    try:
                        target = _resolve_relative(root_path, rel)
                        if target.is_file() or target.is_symlink():
                            target.unlink()
                        removed.append(rel)
                    except (OSError, ValueError):
                        failed.append({"path": rel, "reason": "remove_failed"})
                    continue
                if after_hash is not None and before.get("sha256") == after_hash:
                    continue
                changed_count += 1
                backup = files_dir / rel
                if not before.get("backed_up") or not backup.is_file():
                    failed.append({"path": rel, "reason": "baseline_content_unavailable"})
                    continue
                try:
                    digest = hashlib.sha256(backup.read_bytes()).hexdigest()
                    if digest != before.get("sha256"):
                        failed.append({"path": rel, "reason": "baseline_corrupt"})
                        continue
                    target = _resolve_relative(root_path, rel)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(backup.read_bytes())
                    restored.append(rel)
                except (OSError, ValueError):
                    failed.append({"path": rel, "reason": "restore_failed"})
            if failed:
                status = "partial" if (restored or removed) else "failed"
            elif changed_count == 0:
                status = "nothing_to_rollback"
            else:
                status = "rolled_back"
            if not failed and changed_count:
                verify = self._current_manifest(root_path)
                for rel in sorted(set(base_files) | set(verify)):
                    before = base_files.get(rel)
                    now = verify.get(rel)
                    if before is None and now is not None:
                        failed.append({"path": rel, "reason": "still_present"})
                    elif before is not None and now != before.get("sha256"):
                        failed.append({"path": rel, "reason": "hash_mismatch"})
                if failed:
                    status = "partial" if (restored or removed) else "failed"
        return {
            "ok": status in {"rolled_back", "nothing_to_rollback"},
            "status": status,
            "mission_id": mission_id,
            "scope": normalized,
            "changed_count": changed_count,
            "restored": restored[:200],
            "removed": removed[:200],
            "failed": failed[:50],
        }

    def clear_baseline(self, mission_id: str) -> bool:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(mission_id))[:96] or "mission"
        root = self.baselines_dir / safe
        with self._baseline_lock:
            if root.is_dir():
                shutil.rmtree(root, ignore_errors=True)
                return True
        return False

    def write(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._resolve(params["path"])
        content = params["content"]
        encoded = content.encode("utf-8")
        try:
            if path.exists() and not path.is_file():
                raise ValueError("target is not a regular file")
            current = path.read_bytes() if path.is_file() else b""
            if (
                params.get("expected_sha256")
                and hashlib.sha256(current).hexdigest() != params["expected_sha256"]
            ):
                raise RuntimeError("file changed since it was read; refusing to overwrite")
            backup: Path | None = None
            if path.is_file():
                self.backups.mkdir(parents=True, exist_ok=True, mode=0o700)
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                backup = self.backups / f"{stamp}-{path.name}.bak"
                backup.write_bytes(current)
                try:
                    backup.chmod(0o600)
                except OSError:
                    pass
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(encoded)
        except PermissionError:
            # Never echo the host path or OS error string back to the client:
            # a typed refusal with no internals is enough to diagnose safely.
            raise WorkspaceAccessError("workspace write permission denied") from None
        except OSError:
            raise WorkspaceIOError("workspace write failed due to a filesystem error") from None
        return {
            "path": str(path.relative_to(self.root)),
            "bytes": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "backup": str(backup) if backup else None,
            "created": not bool(current),
        }

    # --------------------------------------------------------------- registry
    def register(self, gateway: ExecutionGateway) -> None:
        gateway.register(
            ActionSpec(
                id="workspace.file.read",
                description="خواندن یک فایل متنی پروژه با محدودیت اندازه و مسیر امن",
                risk=RiskLevel.LOW,
                validate=_validate_read,
                handler=self.read,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.file.list",
                description="فهرست کردن یک پوشهٔ پروژه با فیلتر فایل‌های حساس",
                risk=RiskLevel.LOW,
                validate=_validate_list,
                handler=self.list,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.code.search",
                description="جستجوی متنی در کد پروژه با محدودیت نتایج و اندازه",
                risk=RiskLevel.LOW,
                validate=_validate_search,
                handler=self.search,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.git.status",
                description="خواندن وضعیت شاخه و آخرین کامیت‌های مخزن پروژه",
                risk=RiskLevel.LOW,
                validate=_validate_git,
                handler=self.git_status,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.file.diff",
                description=(
                    "نمایش diff یک فایل یا پوشهٔ پروژه با git (درخت کاری در برابر "
                    "index، یا index در برابر HEAD)؛ فقط‌خواندنی و پالایش‌شده"
                ),
                risk=RiskLevel.LOW,
                validate=_validate_diff,
                handler=self.file_diff,
                model_callable=True,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.test.run",
                description="اجرای مجموعهٔ تست پروژه با تأیید کاربر و خروجی محدود",
                risk=RiskLevel.MEDIUM,
                validate=_validate_test,
                handler=self.run_tests,
                model_callable=False,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.frontend.build",
                description=(
                    "ساخت دوبارهٔ بستهٔ داشبورد با اسکریپت ساخت خود پروژه و گزارش "
                    "کد خروج، زمان و فایل‌های تولیدشده"
                ),
                risk=RiskLevel.MEDIUM,
                validate=_validate_frontend_build,
                handler=self.build_frontend,
                model_callable=False,
            )
        )
        gateway.register(
            ActionSpec(
                id="workspace.file.write",
                description=(
                    "نوشتن فایل پروژه با پشتیبان‌گیری خودکار؛ فقط با تأیید صریح "
                    "و در صورت تطابق هش فایل فعلی"
                ),
                risk=RiskLevel.HIGH,
                validate=_validate_write,
                handler=self.write,
                model_callable=False,
            )
        )
        gateway.register(
            ActionSpec(
                id="opencode.delegate",
                description=(
                    "سپردن یک وظیفهٔ مهندسی واقعی به عامل OpenCode داخل همین پروژه "
                    "و برگرداندن پاسخ متنی آن؛ همیشه نیازمند تأیید صریح است"
                ),
                risk=RiskLevel.HIGH,
                validate=_validate_opencode,
                handler=self.delegate,
                model_callable=True,
            )
        )


TOOL_SCHEMAS["opencode.delegate"] = {
    "parameters": {
        "type": "object",
        "properties": {
            "prompt": {
                "type": "string",
                "description": "The task or question to hand to the OpenCode coding agent",
                "minLength": 1,
                "maxLength": 8_000,
            },
            "agent": {
                "type": "string",
                "description": "Optional OpenCode agent id (e.g. build, plan)",
                "maxLength": 40,
            },
            "timeout_ms": {"type": "integer", "minimum": 10_000, "maximum": 900_000},
            "permissions": {
                "type": "array",
                "description": (
                    "Least-privilege capabilities granted by this approval. "
                    "Defaults to read, edit, and test only."
                ),
                "items": {
                    "type": "string",
                    "enum": [
                        "read",
                        "edit",
                        "test",
                        "shell",
                        "install_packages",
                        "git_push",
                    ],
                },
                "maxItems": 6,
                "uniqueItems": True,
            },
        },
        "required": ["prompt"],
        "additionalProperties": False,
    },
    "timeout_ms": 900_000,
    "permissions": [
        "delegate a bounded, least-privilege coding task to OpenCode inside this project"
    ],
    "category": "workspace",
}

TOOL_SCHEMAS["environment.exec"] = {
    "parameters": {
        "type": "object",
        "properties": {
            "distro": {
                "type": "string",
                "description": "Installed Linux distribution alias",
                "enum": ["ubuntu", "debian", "alpine", "archlinux", "fedora", "kali", "void"],
            },
            "command": {
                "type": "string",
                "description": "Command to run inside the distro; split into argv, never a shell",
                "minLength": 1,
                "maxLength": 2_000,
            },
            "timeout": {"type": "integer", "minimum": 5, "maximum": 600},
        },
        "required": ["distro", "command"],
        "additionalProperties": False,
    },
    "timeout_ms": 600_000,
    "permissions": ["run an argv inside an installed Linux distribution"],
    "category": "environment",
}

TOOL_SCHEMAS["ui.audit"] = {
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
    "timeout_ms": 10_000,
    "permissions": ["read the measured design and tooling audit of the dashboard"],
    "category": "workspace",
}

_OPENCODE_AGENT = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
DELEGATE_DEFAULT_PERMISSIONS = ("read", "edit", "test")
DELEGATE_PERMISSION_NAMES = (
    "read",
    "edit",
    "test",
    "shell",
    "install_packages",
    "git_push",
)


def _validate_opencode(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict) or not set(params).issubset(
        {"prompt", "agent", "timeout_ms", "permissions"}
    ):
        raise ValueError("Unexpected parameters for opencode.delegate")
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if len(prompt) > 8_000:
        raise ValueError("prompt is too long")
    agent = params.get("agent")
    if agent is not None:
        if not isinstance(agent, str) or not _OPENCODE_AGENT.match(agent):
            raise ValueError("agent must be a simple identifier")
    timeout_ms = params.get("timeout_ms", 600_000)
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or not 10_000 <= timeout_ms <= 900_000
    ):
        raise ValueError("timeout_ms must be between 10000 and 900000")
    raw_permissions = params.get("permissions", list(DELEGATE_DEFAULT_PERMISSIONS))
    if not isinstance(raw_permissions, (list, tuple)) or not raw_permissions:
        raise ValueError("permissions must be a non-empty list")
    if len(raw_permissions) > len(DELEGATE_PERMISSION_NAMES):
        raise ValueError("too many permissions")
    permissions: list[str] = []
    for item in raw_permissions:
        if not isinstance(item, str) or item not in DELEGATE_PERMISSION_NAMES:
            raise ValueError(
                f"permissions must be drawn from {', '.join(DELEGATE_PERMISSION_NAMES)}"
            )
        if item not in permissions:
            permissions.append(item)
    result: dict[str, Any] = {
        "prompt": prompt.strip(),
        "timeout_ms": timeout_ms,
        "permissions": permissions,
    }
    if agent is not None:
        result["agent"] = agent
    return result


DELEGATE_PROVIDER_ID = "xgpt-groq"
DELEGATE_MODEL_ID = "qwen/qwen3.8-27b"
DELEGATE_FREE_MODEL = "opencode/deepseek-v4.1-flash-free"
DELEGATE_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
DELEGATE_SECRET_PATTERNS = (
    "*.env*",
    "*/.env*",
    "*credentials*",
    "*secret*",
    "*keystore*",
    "*.keystore",
    "*.jks",
    "*.pem",
    "*.key",
    "*/.ssh/*",
    "*/.git/*",
    "*.sqlite*",
    "*.db*",
    "*pairing-code*",
    "*litellm-gateway*",
    "*provider-credentials*",
)
_DELEGATE_BASH_ALWAYS_DENY = (
    "rm *",
    "rm",
    "sudo *",
    "su *",
    "dd *",
    "mkfs*",
    "chmod *",
    "chown *",
    "curl *",
    "wget *",
    "ssh *",
    "scp *",
    "kill *",
    "pkill *",
    "killall *",
    "reboot*",
    "shutdown*",
    "poweroff*",
    "git commit*",
    "git reset*",
    "git clean*",
    "git checkout*",
    "git restore*",
    "git rebase*",
    "git merge*",
    "*.env*",
    "*/.env*",
    "*credentials*",
    "*keystore*",
    "*.ssh*",
    "*~/.local/share/xgpt-os*",
    "*litellm-gateway*",
    "*pairing-code*",
    "*/.git/config*",
)
_DELEGATE_INSTALL_ALLOW = (
    "pip install *",
    "pip3 install *",
    "python -m pip install *",
    "python3 -m pip install *",
    "npm install*",
    "npm i *",
    "pnpm install*",
    "pnpm add *",
    "yarn add *",
    "yarn install*",
    "bun install*",
    "apt install*",
    "apt-get install*",
    "pkg install*",
)
_DELEGATE_INSTALL_DENY = (
    "pip install*",
    "pip3 install*",
    "* -m pip install*",
    "npm install*",
    "npm i *",
    "pnpm install*",
    "pnpm add*",
    "yarn add*",
    "yarn install*",
    "bun install*",
    "apt install*",
    "apt-get install*",
    "pkg install*",
)
_DELEGATE_TEST_ALLOW = (
    "pytest*",
    "*python -m pytest*",
    "*python3 -m pytest*",
    "npm test*",
    "npm run test*",
    "npm run build*",
    "npx vitest*",
    "vitest*",
    "git status*",
    "git diff*",
    "git log*",
    "git show*",
    "git rev-parse*",
    "git branch*",
)


def _delegate_permissions(permissions: list[str]) -> list[dict[str, str]]:
    """Translate XGPT capabilities into ordered OpenCode V2 permission rules.

    OpenCode evaluates rules in order and the last matching rule wins, so
    broad grants come first, specific capability allows next, and irreversible
    denials (secrets, destructive commands) always come last.
    """

    granted = set(permissions)
    rules: list[dict[str, str]] = []

    def add(action: str, resource: str, effect: str) -> None:
        rules.append({"action": action, "resource": resource, "effect": effect})

    # read / edit: deny by default when capability absent; always block secrets.
    for action in ("read", "edit"):
        add(action, "*", "allow" if action in granted else "deny")
        for pattern in DELEGATE_SECRET_PATTERNS:
            add(action, pattern, "deny")
    # glob/list/grep are read-only discovery tools.
    add("glob", "*", "allow" if "read" in granted else "deny")
    add("grep", "*", "allow" if "read" in granted else "deny")
    # shell is denied broadly unless granted, while test-only commands remain
    # available with the default least-privilege profile.
    add("shell", "*", "allow" if "shell" in granted else "deny")
    if "test" in granted:
        for pattern in _DELEGATE_TEST_ALLOW:
            add("shell", pattern, "allow")
    # Always enforce destructive and secret-access denials.
    for pattern in _DELEGATE_BASH_ALWAYS_DENY:
        add("shell", pattern, "deny")
    if "install_packages" not in granted:
        for pattern in _DELEGATE_INSTALL_DENY:
            add("shell", pattern, "deny")
    if "git_push" not in granted:
        add("shell", "git push*", "deny")
    # Explicit extra capabilities are appended after the broad denials so they
    # only widen the scope the owner actually approved.
    if "install_packages" in granted:
        for pattern in _DELEGATE_INSTALL_ALLOW:
            add("shell", pattern, "allow")
    if "git_push" in granted:
        add("shell", "git push*", "allow")
    # No access outside the workspace, no network tools, no nested agents.
    for action in (
        "external_directory",
        "webfetch",
        "websearch",
        "subagent",
        "execute",
    ):
        add(action, "*", "deny")
    return rules


def _delegate_environment(
    config_home: Path, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """Build a minimal child environment with no unrelated provider secrets."""

    keep = (
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TMPDIR",
        "TMP",
        "TEMP",
        "TERM",
        "COLORTERM",
        "NO_COLOR",
        "FORCE_COLOR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    )
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["XDG_CONFIG_HOME"] = str(config_home)
    if extra:
        env.update(extra)
    return env


def _delegate_preexec(cpu_seconds: int) -> Any:
    """Best-effort per-child CPU and single-file-size limits."""

    def apply() -> None:
        try:
            import resource

            resource.setrlimit(
                resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5)
            )
            resource.setrlimit(
                resource.RLIMIT_FSIZE,
                (DELEGATE_MAX_OUTPUT_BYTES, DELEGATE_MAX_OUTPUT_BYTES),
            )
        except Exception:
            pass

    return apply


def _delegate_config(
    data_dir: Path,
    *,
    permissions: list[str] | None = None,
    route: Any = None,
) -> tuple[Path, dict[str, str], str, Path]:
    """Create a private OpenCode config isolated from global loopback plugins.

    Global OpenCode config points at LiteLLM on :4000 which loops back into
    XGPT's bridge and spawns another OpenCode (recursion). Always use a
    short-lived private XDG_CONFIG_HOME. When a verified ModelRouter route is
    supplied, configure that provider directly; otherwise use the direct Groq
    credential or, as a last resort, an isolated built-in free model. Secrets
    are referenced only by environment placeholder and never written to disk.
    """

    permissions = list(permissions or DELEGATE_DEFAULT_PERMISSIONS)
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    root = Path(tempfile.mkdtemp(prefix="opencode-delegate-", dir=str(data_dir)))
    config_dir = root / "config" / "opencode"
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    extra_env: dict[str, str] = {}
    config: dict[str, Any] = {
        "$schema": "https://opencode.ai/config.json",
        "permissions": _delegate_permissions(permissions),
    }
    if route is not None:
        provider_id = "xgpt-delegate"
        model_id = str(route.model_id)
        context = int(getattr(route.descriptor, "context_length", 0) or 128_000)
        config["providers"] = {
            provider_id: {
                "name": f"XGPT Router ({route.provider_id})",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {
                    "baseURL": str(route.config.base_url),
                    "apiKey": "{env:XGPT_DELEGATE_API_KEY}",
                },
                "models": {
                    model_id: {
                        "name": model_id,
                        "limit": {
                            "context": max(context, 8_192),
                            "output": min(8_192, max(1_024, context // 4)),
                        },
                        "capabilities": {
                            "tools": True,
                            "input": ["text"],
                            "output": ["text"],
                        },
                    }
                },
            }
        }
        model = f"{provider_id}/{model_id}"
        extra_env["XGPT_DELEGATE_API_KEY"] = str(route.config.api_key or "")
    elif os.environ.get("GROQ_API_KEY"):
        config["providers"] = {
            DELEGATE_PROVIDER_ID: {
                "name": "XGPT Groq Direct",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {
                    "baseURL": "https://api.groq.com/openai/v1",
                    "apiKey": "{env:GROQ_API_KEY}",
                },
                "models": {
                    DELEGATE_MODEL_ID: {
                        "name": DELEGATE_MODEL_ID,
                        # Groq free tier is TPM constrained; keep the context
                        # declaration honest and modest for this route.
                        "limit": {"context": 131_072, "output": 8_192},
                        "capabilities": {
                            "tools": True,
                            "input": ["text"],
                            "output": ["text"],
                        },
                    }
                },
            }
        }
        model = f"{DELEGATE_PROVIDER_ID}/{DELEGATE_MODEL_ID}"
        extra_env["GROQ_API_KEY"] = str(os.environ["GROQ_API_KEY"])
    else:
        # No isolated direct credential: still avoid the global recursive
        # config and use OpenCode's own isolated free catalog route.
        model = DELEGATE_FREE_MODEL
    config["model"] = model
    config["small_model"] = model
    target = config_dir / "opencode.json"
    target.write_text(json.dumps(config, indent=2), encoding="utf-8")
    os.chmod(target, 0o600)
    (root / "stdout.jsonl").touch(mode=0o600)
    (root / "stderr.log").touch(mode=0o600)
    env = _delegate_environment(root / "config", extra_env)
    return root, env, model, target

def _opencode_text(raw: str) -> str:
    """Extract readable text from ``opencode run --format json`` output.

    OpenCode streams one JSON object per line. Unknown shapes and plain text
    lines are preserved as-is so a format change is visible, not swallowed.
    """

    if not raw:
        return ""
    pieces: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("{"):
            pieces.append(stripped)
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            pieces.append(stripped)
            continue
        if not isinstance(event, dict):
            continue
        candidates: list[Any] = [event.get("text")]
        part = event.get("part")
        if isinstance(part, dict):
            candidates.append(part.get("text"))
        content = event.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    candidates.append(item.get("text"))
        for value in candidates:
            if isinstance(value, str) and value:
                pieces.append(value)
                break
    joined = "\n".join(pieces).strip()
    return joined if joined else raw.strip()


def tool_parameters(action_id: str) -> dict[str, Any]:
    """JSON schema describing one action's parameters.

    The dashboard renders its input form from this single source of truth, so
    a button can never silently send a payload Core would reject.
    """

    schema = TOOL_SCHEMAS.get(action_id, {}).get("parameters")
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    return schema


def tool_registry(gateway: ExecutionGateway) -> list[dict[str, Any]]:
    """Describe every registered action with real schema and policy metadata."""

    items: list[dict[str, Any]] = []
    for action_id, spec in sorted(gateway.actions.items()):
        schema = TOOL_SCHEMAS.get(action_id, {})
        items.append(
            {
                "id": action_id,
                "description": spec.description,
                "risk": spec.risk.value,
                "requires_approval": spec.risk in {RiskLevel.MEDIUM, RiskLevel.HIGH},
                "model_callable": spec.model_callable,
                "parameters": schema.get("parameters", {"type": "object"}),
                "timeout_ms": schema.get("timeout_ms"),
                "permissions": schema.get("permissions", []),
                "category": schema.get("category", "device"),
                "backend": "execution_gateway",
            }
        )
    return items
