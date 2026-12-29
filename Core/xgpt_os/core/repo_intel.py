"""Read-only repository intelligence and controlled-cleanup manifests.

Classifies files as ACTIVE / REQUIRED / LEGACY / DUPLICATE / UNUSED / BROKEN /
INCOMPLETE / GENERATED / UNKNOWN with evidence for every decision. It never
deletes, moves or rewrites files. Quarantine is represented only as a manifest
of candidates for explicit owner approval; sensitive files (``.env``, keystores,
``.git``) are never read and never proposed for cleanup.
"""

from __future__ import annotations

import ast
import hashlib
import os
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

CATEGORIES = (
    "ACTIVE",
    "REQUIRED",
    "LEGACY",
    "DUPLICATE",
    "UNUSED",
    "BROKEN",
    "INCOMPLETE",
    "GENERATED",
    "UNKNOWN",
)

MAX_FILES = 5000
MAX_LIST_PER_CATEGORY = 120
MAX_HASH_BYTES = 1024 * 1024
MAX_PARSE_BYTES = 512 * 1024
_SKIP_DIRS = frozenset(
    {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
     ".mypy_cache", ".ruff_cache", ".gradle", ".idea", ".cache"}
)
_SENSITIVE_NAMES = frozenset({".env"})
_SENSITIVE_SUFFIXES = (".keystore", ".jks", ".p12", ".pfx")
_CANONICAL_DOCS = frozenset(
    {
        "PROJECT-DNA.md",
        "ARCHITECTURE-MAP.md",
        "RUNTIME-DEPENDENCY-MAP.md",
        "CAPABILITY-REGISTRY-AUDIT.md",
        "TECHNICAL-DEBT-REPORT.md",
        "XGPT-VERIFICATION-LOG.md",
        "XGPT-ENGINEERING-REGISTRY.json",
        "AGENT-TEAM.md",
        "REPOSITORY-INTELLIGENCE.md",
    }
)
_CODE_SUFFIXES = (".py", ".java", ".kt", ".ts", ".tsx", ".js", ".jsx")
_ASSET_SUFFIXES = (".json", ".md", ".sh", ".xml", ".yaml", ".yml", ".sql", ".html", ".css", ".toml")
_LEGACY_SUFFIXES = (".bak", ".orig", ".old", ".rej")
_UNUSED_NAMES = frozenset({".DS_Store", "Thumbs.db"})
_UNUSED_SUFFIXES = (".tmp", ".part", ".swp", ".swo", "~")
_GENERATED_DIR_MARKERS = (
    "Core/frontend/dist/",
    "android/app/build/",
    "Core/frontend/node_modules/",
    "android/.gradle/",
)


def _looks_sensitive(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if name in _SENSITIVE_NAMES or name.startswith(".env."):
        return True
    if any(name.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES):
        return True
    if name.endswith(".keystore") or "keystore/" in rel:
        return True
    if ".git" in parts:
        return True
    return False


def _is_generated(rel: str, name: str) -> bool:
    if any(rel.startswith(marker) for marker in _GENERATED_DIR_MARKERS):
        return True
    if "/__pycache__/" in rel or name.endswith((".pyc", ".pyo", ".class", ".idsig")):
        return True
    if rel.endswith("android/app/src/main/assets/runtime.zip"):
        return True
    if rel.endswith("android/app/src/main/assets/runtime.version"):
        return True
    if name.endswith((".tsbuildinfo", ".log")) and "/docs/" not in rel:
        return True
    if rel.endswith("/frontend/dist/index.html"):
        return True
    return False


def _is_legacy(rel: str, name: str) -> bool:
    if name.endswith(_LEGACY_SUFFIXES) or ".bak" in name:
        return True
    if rel.startswith("Core/docs/XGPT-") and name not in _CANONICAL_DOCS:
        return True
    return False


def _is_required(rel: str) -> bool:
    if rel in {"Installer.py", "request.py", "AGENTS.md", "Core/pyproject.toml"}:
        return True
    if rel.startswith("Core/requirements"):
        return True
    if rel.startswith("android/") and rel.endswith(
        ("build_apk.sh", "bundle_runtime.sh", "verify_apk.sh", "AndroidManifest.xml")
    ):
        return True
    if rel.startswith("android/builder/") and rel.endswith((".sh", ".md")):
        return True
    if rel.startswith("android/app/src/main/res/"):
        return True
    if rel in {"Core/frontend/package.json", "Core/frontend/index.html"}:
        return True
    if rel.startswith("Core/frontend/") and rel.endswith(
        ("vite.config.ts", "vite.config.js", "tsconfig.json", "package-lock.json")
    ):
        return True
    return False


def _is_active(rel: str) -> bool:
    if rel.startswith(("Core/xgpt_os/", "Core/tests/", "Core/scripts/")):
        return True
    if rel.startswith("Core/frontend/src/"):
        return True
    if rel.startswith("android/app/src/main/java/") or rel.startswith(
        "android/app/src/main/assets/offline.html"
    ):
        return True
    if rel.startswith("Core/docs/") and rel.rsplit("/", 1)[-1] in _CANONICAL_DOCS:
        return True
    if rel in {"README.md", "Core/README.md", "android/README.md"}:
        return True
    return False


def _syntax_ok(path: Path) -> tuple[bool, str]:
    try:
        if path.stat().st_size > MAX_PARSE_BYTES:
            return True, "file too large for syntax parse"
        data = path.read_bytes()
        if b"\x00" in data:
            return True, "binary content skipped"
        ast.parse(data.decode("utf-8"))
        return True, ""
    except SyntaxError as error:
        return False, f"Python syntax error line {error.lineno}: {error.msg}"
    except (UnicodeDecodeError, OSError) as error:
        return False, f"unreadable source: {type(error).__name__}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class RepositoryIntelligence:
    """Read-only snapshot builder; safe to call repeatedly (no writes)."""

    def __init__(self, project_root: Path, data_dir: Path | None = None) -> None:
        self.root = Path(project_root).resolve()
        self.data_dir = Path(data_dir) if data_dir is not None else None

    def _classify(
        self, path: Path, rel: str, base_hashes: dict[str, str]
    ) -> dict[str, Any]:
        name = rel.rsplit("/", 1)[-1]
        item: dict[str, Any] = {
            "path": rel,
            "size": 0,
            "category": "UNKNOWN",
            "reasons": [],
            "sensitive": False,
        }
        reasons: list[str] = item["reasons"]
        try:
            stat = path.lstat()
        except OSError as error:
            item["category"] = "BROKEN"
            reasons.append(f"stat failed: {type(error).__name__}")
            return item
        item["size"] = int(stat.st_size)

        if path.is_symlink() and not path.exists():
            item["category"] = "BROKEN"
            reasons.append("symlink target does not exist")
            return item

        if _looks_sensitive(rel):
            item["sensitive"] = True
            item["category"] = "REQUIRED"
            reasons.append("local secret/signing path (content intentionally not read)")
            return item

        if _is_generated(rel, name):
            item["category"] = "GENERATED"
            reasons.append("build/runtime output not source")
            return item
        if _is_legacy(rel, name):
            item["category"] = "LEGACY"
            reasons.append("historical backup/superseded document")
            return item
        if name in _UNUSED_NAMES or name.endswith(_UNUSED_SUFFIXES):
            item["category"] = "UNUSED"
            reasons.append("temporary/swap artifact")
            return item

        if path.is_file() and name.endswith(".py"):
            ok, detail = _syntax_ok(path)
            if not ok:
                item["category"] = "BROKEN"
                reasons.append(detail)
                return item

        if path.is_file() and stat.st_size == 0 and name != "__init__.py" and name != ".gitkeep":
            if name.endswith(_CODE_SUFFIXES + _ASSET_SUFFIXES):
                item["category"] = "INCOMPLETE"
                reasons.append("zero-byte file")
                return item

        duplicate_of = base_hashes.get(rel)
        if duplicate_of and path.is_file():
            item["duplicate_of"] = duplicate_of
            same_name = duplicate_of.rsplit("/", 1)[-1] == name
            if same_name or rel.startswith("Core/docs/"):
                item["category"] = "DUPLICATE"
                reasons.append(f"identical content to {duplicate_of}")
                return item

        if _is_required(rel):
            item["category"] = "REQUIRED"
            reasons.append("build/install/runtime entrypoint or configuration")
            return item
        if _is_active(rel):
            item["category"] = "ACTIVE"
            reasons.append("canonical source/test/script")
            return item
        if path.is_dir():
            item["category"] = "REQUIRED"
            reasons.append("directory")
            return item
        reasons.append("no ownership rule matched")
        return item

    def snapshot(self) -> dict[str, Any]:
        created_at = time.time()
        category_counts: dict[str, int] = {name: 0 for name in CATEGORIES}
        entries: list[dict[str, Any]] = []
        skipped_dirs: list[str] = []
        truncated = False

        # First pass: collect files; skip heavy/generated dependency trees.
        paths: list[tuple[Path, str]] = []
        for current, dirnames, filenames in os.walk(self.root):
            current_path = Path(current)
            rel_dir = current_path.relative_to(self.root).as_posix()
            kept: list[str] = []
            for dirname in sorted(dirnames):
                rel_child = dirname if rel_dir == "." else f"{rel_dir}/{dirname}"
                if dirname in _SKIP_DIRS or rel_child.startswith("android/app/build"):
                    skipped_dirs.append(rel_child)
                    category_counts["GENERATED"] += 1
                    continue
                kept.append(dirname)
            dirnames[:] = kept
            for filename in sorted(filenames):
                rel = filename if rel_dir == "." else f"{rel_dir}/{filename}"
                paths.append((current_path / filename, rel))
                if len(paths) >= MAX_FILES:
                    truncated = True
                    break
            if truncated:
                break

        # Duplicate detection (content hash) among small, non-sensitive files.
        digests: dict[str, list[str]] = defaultdict(list)
        sizes: dict[str, int] = {}
        for path, rel in paths:
            try:
                stat = path.lstat()
            except OSError:
                continue
            if not path.is_file() or path.is_symlink():
                continue
            if _looks_sensitive(rel) or stat.st_size == 0 or stat.st_size > MAX_HASH_BYTES:
                continue
            if "/frontend/dist/" in rel or rel.startswith("android/app/build/"):
                continue
            try:
                digest = _sha256(path)
            except OSError:
                continue
            digests[digest].append(rel)
            sizes[rel] = stat.st_size

        base_hashes: dict[str, str] = {}
        duplicate_groups: list[dict[str, Any]] = []
        for digest, members in digests.items():
            if len(members) < 2:
                continue
            # Prefer the canonical (non-legacy, non-test-artifact) path as root.
            chosen = sorted(members, key=lambda item: (not _is_legacy(item, item.rsplit("/", 1)[-1]), item))[0]
            for member in members:
                if member != chosen:
                    base_hashes[member] = chosen
            duplicate_groups.append({"sha256": digest, "size": sizes.get(chosen, 0), "paths": sorted(members)})

        for path, rel in paths:
            try:
                item = self._classify(path, rel, base_hashes)
            except Exception as error:  # defense in depth: never crash a scan
                item = {
                    "path": rel,
                    "size": 0,
                    "category": "UNKNOWN",
                    "reasons": [f"classifier error: {type(error).__name__}"],
                    "sensitive": False,
                }
            category_counts[item["category"]] += 1
            entries.append(item)

        by_category: dict[str, list[dict[str, Any]]] = {name: [] for name in CATEGORIES}
        for item in entries:
            by_category[item["category"]].append(item)

        quarantine_candidates: list[dict[str, Any]] = []
        quarantine_stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(created_at))
        for category in ("LEGACY", "DUPLICATE", "UNUSED", "BROKEN", "INCOMPLETE"):
            for item in by_category[category]:
                if item.get("sensitive"):
                    continue
                quarantine_candidates.append(
                    {
                        "path": item["path"],
                        "category": category,
                        "reasons": list(item["reasons"]),
                        "requires_review": True,
                        "suggested_quarantine_path": (
                            f"quarantine/{quarantine_stamp}/{item['path']}"
                        ),
                    }
                )

        return {
            "root": str(self.root),
            "generated_at": created_at,
            "read_only": True,
            "deletes_files": False,
            "summary": {
                "categories": category_counts,
                "scanned_paths": len(entries),
                "truncated": truncated,
                "skipped_directories": len(skipped_dirs),
                "max_files": MAX_FILES,
            },
            "categories": {
                category: [dict(item) for item in by_category[category][:MAX_LIST_PER_CATEGORY]]
                for category in CATEGORIES
            },
            "duplicates": duplicate_groups[:40],
            "quarantine_manifest": {
                "action": "none (manifest only; owner approval required)",
                "timestamp": quarantine_stamp,
                "candidate_count": len(quarantine_candidates),
                "candidates": quarantine_candidates[:MAX_LIST_PER_CATEGORY],
                "excluded_sensitive": True,
            },
            "skipped_directories_sample": skipped_dirs[:40],
        }
