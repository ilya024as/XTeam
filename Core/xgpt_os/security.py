from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xgpt_os.config import Settings, default_origins
from xgpt_os.database import Database

SESSION_COOKIE = "xgpt_session"
CSRF_COOKIE = "xgpt_csrf"
CSRF_HEADER = "x-csrf-token"
HANDOFF_FILENAME = "auto-pair-handoff.json"
HANDOFF_TTL_SECONDS = 5 * 60
# A trusted device is the loopback browser or capsule WebView that already
# proved ownership once (pairing code or launcher handoff). Its credential is
# never an authentication by itself: it only re-mints the same short-lived
# session (I3/I8 are unchanged), it is stored as a SHA-256 hash in a 0600 file
# inside the private state directory, and it slides forward only while it is
# actually used — dying after TRUSTED_TTL_SECONDS of disuse and at the absolute
# TRUSTED_ABSOLUTE_CAP_SECONDS age. Logout revokes the credential it presented,
# so an explicit sign-out still wins over automatic re-entry.
TRUSTED_COOKIE = "xgpt_trusted"
TRUSTED_FILENAME = "trusted-devices.json"
TRUSTED_TTL_SECONDS = 30 * 24 * 60 * 60
TRUSTED_ABSOLUTE_CAP_SECONDS = 365 * 24 * 60 * 60
TRUSTED_MAX_DEVICES = 8
# At most one file rewrite per device per hour keeps a busy API off the disk.
TRUSTED_TOUCH_INTERVAL_SECONDS = 60 * 60
_TRUSTED_LOCK = threading.Lock()
# Automatic, code-free re-entry for an already-paired device is implemented by
# renewing the SAME live session. It never mints a second credential and never
# changes the token hash, so conversation/mission ownership (I8) is preserved.
# An absolute cap prevents a session from living forever (I3/I8).
SESSION_RENEW_ABSOLUTE_CAP_SECONDS = 7 * 24 * 60 * 60
SESSION_RENEW_THROTTLE_SECONDS = 60 * 60
_RENEW_THROTTLE: dict[str, float] = {}
_RENEW_LOCK = threading.Lock()
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s,;]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)"
            r"\s*[=:]\s*)[^\s,;]+"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    # Groq-style keys (`gsk_…`) have no `sk-` prefix and used to survive.
    (re.compile(r"\bgsk_[A-Za-z0-9_]{8,}\b"), "[REDACTED]"),
    (
        # Quoted JSON form emitted by stored provider configuration:
        # {"api_key":"…"} — the bare `api_key:` pattern stops at the quote.
        re.compile(
            r"(?i)([\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token"
            r"|token|secret|password)[\"']?\s*[:=]\s*[\"'])[\s\S]{0,4096}?(?=[\"']?\s*[,}])"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    # Fine-grained GitHub PATs use an underscore prefix.
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:xox[baprs]|xapp)-[A-Za-z0-9-]{10,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"(?i)\baws_secret_access_key\s*[:=]\s*[A-Za-z0-9/+=]{16,}"
        ),
        "[REDACTED]",
    ),
    (
        # JWT: header.payload.signature; each segment is base64url and long
        # enough that ordinary dotted text does not match.
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
        ),
        "[REDACTED]",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED PRIVATE KEY]",
    ),
)
_SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def contains_secret(text: str) -> bool:
    """True when text looks like it contains a credential.

    Memory write rejection and log redaction must agree on the same patterns;
    keeping one canonical list avoids a key that is redacted in logs but stored
    verbatim in memory.
    """

    if not text:
        return False
    return any(pattern.search(text) for pattern, _replacement in _SECRET_PATTERNS)


def redact_secrets(text: str, extra_values: tuple[str, ...] = ()) -> str:
    """Remove credentials from logs, errors and any text sent to a model."""

    if not text:
        return text
    redacted = text
    values = list(extra_values)
    for name, value in os.environ.items():
        if len(value) >= 8 and any(hint in name.upper() for hint in _SECRET_ENV_HINTS):
            values.append(value)
    for value in values:
        if len(value) >= 8:
            redacted = redacted.replace(value, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def sanitize_for_model(text: str) -> str:
    """Defense-in-depth for memory/context: never send secrets to free models."""

    return redact_secrets(text)


def _write_private_json(path: Path, payload: dict[str, object]) -> None:
    """Atomically write a 0600 JSON file inside the private XGPT state directory."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    descriptor, temporary_path = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    finally:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass


def handoff_path(data_dir: Path) -> Path:
    return data_dir / HANDOFF_FILENAME


def issue_handoff_token(
    data_dir: Path,
    *,
    ttl_seconds: int = HANDOFF_TTL_SECONDS,
) -> str:
    """Create a single-use, short-lived token for automatic browser sign-in.

    The launcher puts this token in the URL *fragment* (never sent to the server
    in request lines or logs). The dashboard exchanges it once for an HttpOnly
    session cookie, so the user never has to copy a pairing code.
    """
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(seconds=max(30, min(ttl_seconds, 3600)))
    _write_private_json(
        handoff_path(data_dir),
        {"digest": secret_hash(token), "expires_at": expires_at.isoformat()},
    )
    return token


def _claim_handoff(path: Path) -> Path | None:
    """Move the token file aside in one atomic step.

    ``read -> unlink`` let two concurrent handoff requests both validate the
    same token before either removed it, so a single-use token could be spent
    twice. ``os.rename`` is atomic on the same directory: exactly one caller
    can win the claim, everyone else sees ``ENOENT``.
    """
    claimed = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.claim")
    try:
        os.rename(path, claimed)
    except OSError:
        return None
    return claimed


def _restore_claim(claimed: Path, target: Path) -> None:
    """Put a non-matching token file back so a typo cannot burn the handoff.

    A hard link would restore the file without any window, but CPython on
    Android does not expose ``os.link`` (verified: ``hasattr(os, "link")`` is
    False on this device), so the rename fallback is the real path here.
    """
    link = getattr(os, "link", None)
    if link is not None:
        try:
            link(claimed, target)
        except FileExistsError:
            pass
        except OSError:
            link = None
        else:
            try:
                claimed.unlink()
            except OSError:
                pass
            return
    # Only restore when the slot is still free: a token issued meanwhile is
    # newer than the rejected file and must win.
    if not target.exists():
        try:
            os.rename(claimed, target)
            return
        except OSError:
            pass
    try:
        claimed.unlink()
    except OSError:
        pass


def consume_handoff_token(
    data_dir: Path,
    candidate: str,
    *,
    path: Path | None = None,
) -> bool:
    """Validate and burn a handoff token. Invalid guesses never delete the file."""
    if not isinstance(candidate, str) or not candidate or len(candidate) > 256:
        return False
    target = path or handoff_path(data_dir)
    claimed = _claim_handoff(target)
    if claimed is None:
        return False
    try:
        payload = json.loads(claimed.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        _restore_claim(claimed, target)
        return False
    digest = payload.get("digest") if isinstance(payload, dict) else None
    expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
    try:
        expiry = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else None
    except ValueError:
        expiry = None
    if not isinstance(digest, str) or expiry is None or expiry.tzinfo is None:
        _restore_claim(claimed, target)
        return False
    if expiry <= datetime.now(UTC):
        try:
            claimed.unlink()
        except OSError:
            pass
        return False
    if not constant_time_equal(secret_hash(candidate), digest):
        _restore_claim(claimed, target)
        return False
    try:
        claimed.unlink()
    except OSError:
        pass
    return True


class PairingService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        pairing_code: str | None = None,
        pairing_code_path: Path | None = None,
    ):
        self.database = database
        self.settings = settings
        self._lock = threading.Lock()
        self._used = False
        self._used_hash: str | None = None
        self._pairing_code_path = pairing_code_path
        default_ttl = timedelta(seconds=settings.pairing_ttl_seconds)
        restored: tuple[str, datetime] | None = None
        if pairing_code is None and pairing_code_path is not None:
            # A restart must not silently invalidate a code the owner already
            # copied. The file is deleted on a successful pairing and carries
            # its own expiry, so reusing a live code cannot revive a used one.
            restored = read_live_pairing_code(pairing_code_path)
        if pairing_code is not None:
            self.pairing_code = pairing_code
            self._expires_at = datetime.now(UTC) + default_ttl
        elif restored is not None:
            self.pairing_code, self._expires_at = restored
        else:
            self.pairing_code = secrets.token_urlsafe(18)
            self._expires_at = datetime.now(UTC) + default_ttl
        self._pairing_hash = secret_hash(self.pairing_code)
        if pairing_code_path is not None:
            self._write_pairing_file()

    def _write_pairing_file(self) -> None:
        assert self._pairing_code_path is not None
        _write_private_json(
            self._pairing_code_path,
            {"code": self.pairing_code, "expires_at": self._expires_at.isoformat()},
        )

    def _create_session(self, csrf_token: str | None = None) -> tuple[str, str, datetime]:
        session_token = secrets.token_urlsafe(32)
        # A trusted-device re-entry binds the CSRF token the browser is
        # already holding so the very request that re-minted the session can
        # still pass the double-submit check; every other login mints a fresh
        # one.
        csrf = csrf_token or secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(seconds=self.settings.session_ttl_seconds)
        self.database.create_session(
            secret_hash(session_token), secret_hash(csrf), expires_at.isoformat()
        )
        return session_token, csrf, expires_at

    def issue_new_session(self, csrf_token: str | None = None) -> tuple[str, str, datetime]:
        """Issue a session without a pairing code (used by the local handoff flow)."""
        with self._lock:
            return self._create_session(csrf_token)

    def _adopt_live_file_code(self) -> bool:
        """Adopt the code currently stored on disk when it differs from memory.

        The pairing file is the single source of truth for `Xgpt pairing-code`:
        a long-lived service mints its code once, so it must accept a fresher
        code the owner minted afterwards and reject a code that has expired.
        The file is 0600 inside the private state directory and is deleted the
        moment a code is redeemed, so it is not a weaker channel than memory.
        """

        if self._pairing_code_path is None:
            return False
        live = read_live_pairing_code(self._pairing_code_path)
        if live is None:
            return False
        code, expires_at = live
        if constant_time_equal(secret_hash(code), self._pairing_hash):
            self._expires_at = expires_at
            return True
        self.pairing_code = code
        self._expires_at = expires_at
        self._pairing_hash = secret_hash(code)
        return True

    def _reopen_with_new_code(self) -> bool:
        """Re-open the pairing window only for a genuinely new minted code.

        `_used` blocks a replay of the code that was just redeemed. The file is
        deleted on a successful pair, so a live file can only reappear when the
        owner ran `Xgpt pairing-code` again; that is a new window, not a replay
        of the old code.
        """

        if self._pairing_code_path is None:
            return False
        live = read_live_pairing_code(self._pairing_code_path)
        if live is None:
            return False
        if constant_time_equal(secret_hash(live[0]), self._used_hash or ""):
            return False
        self._used = False
        self._used_hash = None
        return True

    def issue_session(self, candidate: str) -> tuple[str, str, datetime] | None:
        with self._lock:
            if self._used and not self._reopen_with_new_code():
                return None
            self._adopt_live_file_code()
            if datetime.now(UTC) >= self._expires_at:
                return None
            if not constant_time_equal(secret_hash(candidate), self._pairing_hash):
                return None
            issued = self._create_session()
            self._used = True
            self._used_hash = self._pairing_hash
            if self._pairing_code_path is not None:
                try:
                    self._pairing_code_path.unlink()
                except FileNotFoundError:
                    pass
            return issued


def read_live_pairing_code(path: Path) -> tuple[str, datetime] | None:
    """Return the persisted code and its expiry if it is still usable.

    The pairing file is removed when a code is successfully redeemed, so the
    presence of a valid, unexpired file proves the code was never used. That is
    what makes it safe to survive a runtime restart.
    """

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        code = payload.get("code") if isinstance(payload, dict) else None
        expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
        expiry = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        not isinstance(code, str)
        or not code
        or expiry is None
        or expiry.tzinfo is None
        or expiry <= datetime.now(UTC)
    ):
        return None
    return code, expiry


def read_pairing_code(path: Path) -> str | None:
    live = read_live_pairing_code(path)
    return live[0] if live is not None else None


def mint_pairing_code(path: Path, ttl_seconds: int) -> tuple[str, datetime]:
    """Mint and persist a fresh one-time pairing code.

    `Xgpt pairing-code` uses this when the stored code has already expired: the
    running service adopts the file on the next pairing attempt instead of
    forcing the owner to restart the whole Runtime just to log in again.
    """

    ttl = max(30, int(ttl_seconds))
    code = secrets.token_urlsafe(18)
    expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
    _write_private_json(
        path, {"code": code, "expires_at": expires_at.isoformat()}
    )
    return code, expires_at


# --------------------------------------------------------------------------
# Trusted local device: the "always logged in on this device" credential.
#
# It only ever *re-mints* the short-lived session; pairing, CSRF, ownership
# and revocation rules are untouched. The raw token exists in exactly two
# places — the Set-Cookie header and the browser jar — while the0600 file
# under the private state directory stores its SHA-256 hash, so a leaked file
# is not a usable credential.
# --------------------------------------------------------------------------


def trusted_devices_path(data_dir: Path) -> Path:
    return data_dir / TRUSTED_FILENAME


def _read_trusted_devices(path: Path) -> list[dict[str, str]]:
    """Load live device entries; malformed or expired rows are dropped.

    Failing closed (no devices) on an unreadable file is deliberate: the
    owner simply types the pairing code once instead of silently skipping
    the ownership proof.
    """

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    raw_entries = payload.get("devices") if isinstance(payload, dict) else None
    if not isinstance(raw_entries, list):
        return []
    now = datetime.now(UTC)
    devices: list[dict[str, str]] = []
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        token_hash = entry.get("token_hash")
        created_at = entry.get("created_at")
        expires_at = entry.get("expires_at")
        last_used_at = entry.get("last_used_at")
        if not isinstance(token_hash, str) or not token_hash:
            continue
        if not all(isinstance(value, str) for value in (created_at, expires_at)):
            continue
        try:
            created = datetime.fromisoformat(created_at)
            expiry = datetime.fromisoformat(expires_at)
        except ValueError:
            continue
        if created.tzinfo is None or expiry.tzinfo is None or expiry <= now:
            continue
        if not isinstance(last_used_at, str):
            last_used_at = created_at
        devices.append(
            {
                "token_hash": token_hash,
                "created_at": created_at,
                "last_used_at": last_used_at,
                "expires_at": expires_at,
            }
        )
    return devices


def _write_trusted_devices(path: Path, devices: list[dict[str, str]]) -> None:
    """Persist newest-first, capped at ``TRUSTED_MAX_DEVICES``, as 0600 JSON."""

    devices.sort(key=lambda entry: entry["created_at"], reverse=True)
    _write_private_json(path, {"devices": devices[:TRUSTED_MAX_DEVICES]})


def issue_trusted_device(data_dir: Path) -> str:
    """Mint the device credential for a login that just proved ownership.

    Returns the raw token (cookie only); the file keeps its hash.
    """

    token = secrets.token_urlsafe(32)
    token_hash = secret_hash(token)
    now = datetime.now(UTC)
    path = trusted_devices_path(data_dir)
    with _TRUSTED_LOCK:
        devices = [
            entry for entry in _read_trusted_devices(path)
            if entry["token_hash"] != token_hash
        ]
        devices.append(
            {
                "token_hash": token_hash,
                "created_at": now.isoformat(),
                "last_used_at": now.isoformat(),
                "expires_at": (now + timedelta(seconds=TRUSTED_TTL_SECONDS)).isoformat(),
            }
        )
        _write_trusted_devices(path, devices)
    return token


def match_trusted_device(data_dir: Path, raw_token: str | None) -> str | None:
    """Validate a presented device credential and slide its expiry forward.

    Returns the stored hash on success — the caller never needs the raw value
    again — and ``None`` when the credential is absent, unknown or expired.
    The file is rewritten at most once an hour per device.
    """

    if not raw_token:
        return None
    token_hash = secret_hash(raw_token)
    now = datetime.now(UTC)
    path = trusted_devices_path(data_dir)
    with _TRUSTED_LOCK:
        devices = _read_trusted_devices(path)
        matched: dict[str, str] | None = None
        changed = False
        for entry in devices:
            if not constant_time_equal(entry["token_hash"], token_hash):
                continue
            try:
                created = datetime.fromisoformat(entry["created_at"])
                last_used = datetime.fromisoformat(entry["last_used_at"])
            except ValueError:
                break
            if (now - last_used).total_seconds() < TRUSTED_TOUCH_INTERVAL_SECONDS:
                matched = entry
                break
            # Slide, but never past the absolute device age cap; a credential
            # at its cap is spent and must not resurrect itself.
            new_expiry = min(
                now + timedelta(seconds=TRUSTED_TTL_SECONDS),
                created + timedelta(seconds=TRUSTED_ABSOLUTE_CAP_SECONDS),
            )
            if new_expiry <= now:
                devices.remove(entry)
                changed = True
                break
            entry["last_used_at"] = now.isoformat()
            entry["expires_at"] = new_expiry.isoformat()
            matched = entry
            changed = True
            break
        if matched is None:
            if changed:
                _write_trusted_devices(path, devices)
            return None
        if changed:
            _write_trusted_devices(path, devices)
        return token_hash


def presented_trusted_token(request: Request) -> str | None:
    """The live device credential on this request, if there is one.

    A repeat login from an already-trusted browser (a launcher handoff on
    every `Xgpt open`, or re-pairing) refreshes that same credential instead
    of minting another entry, so routine launches cannot churn the bounded
    device list out from under a different device — the capsule never uses a
    handoff after install and must keep its own entry.
    """

    raw = request.cookies.get(TRUSTED_COOKIE)
    if not raw:
        return None
    settings: Settings = request.app.state.settings
    return raw if match_trusted_device(settings.data_dir, raw) is not None else None


def revoke_trusted_device(data_dir: Path, raw_token: str | None) -> bool:
    """Drop one device credential — logout must end automatic re-entry."""

    if not raw_token:
        return False
    token_hash = secret_hash(raw_token)
    path = trusted_devices_path(data_dir)
    with _TRUSTED_LOCK:
        devices = _read_trusted_devices(path)
        kept = [
            entry for entry in devices
            if not constant_time_equal(entry["token_hash"], token_hash)
        ]
        if len(kept) == len(devices):
            return False
        _write_trusted_devices(path, kept)
    return True


def set_session_cookies(
    request: Request,
    response: Response,
    issued: tuple[str, str, datetime],
    *,
    trusted_token: str | None = None,
) -> str:
    """Attach the HttpOnly session cookie, the readable CSRF cookie and the
    device credential to a response.

    ``trusted_token=None`` mints a new device credential, which is right when
    a pairing code or a launcher handoff has just proved ownership. Passing
    the credential the browser presented refreshes its max-age without
    creating a second device entry (trusted-device re-entry).
    """

    settings: Settings = request.app.state.settings
    session_token, csrf_token, expires_at = issued
    origin = request.headers.get("origin", "")
    secure = request.url.scheme == "https" or urlsplit(origin).scheme == "https"
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=settings.session_ttl_seconds,
        path="/api/v1",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="strict",
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    device_token = trusted_token or issue_trusted_device(settings.data_dir)
    response.set_cookie(
        TRUSTED_COOKIE,
        device_token,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=TRUSTED_TTL_SECONDS,
        path="/api/v1",
    )
    return expires_at.isoformat()


def trusted_device_upgrade(
    request: Request, response: Response
) -> dict[str, str] | None:
    """Re-mint the session for a device that already proved ownership.

    Called only when the session cookie is absent, unknown or expired — never
    to extend a live session, and never for a request whose CSRF double-submit
    pair does not match (a cross-site write cannot ride in on this path).
    Returns ``require_session``'s shape, or ``None`` when no code-free entry is
    possible, so the caller keeps the ordinary 401 and the pairing screen.
    """

    settings: Settings = request.app.state.settings
    database: Database = request.app.state.database
    raw_device = request.cookies.get(TRUSTED_COOKIE)
    if not raw_device:
        return None
    if match_trusted_device(settings.data_dir, raw_device) is None:
        database.add_audit(
            "anonymous",
            "auth.trusted",
            "DENY",
            {"reason": "invalid_or_expired_trusted_device"},
        )
        return None
    csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
    csrf_header = request.headers.get(CSRF_HEADER, "")
    safe_method = request.method.upper() in _SAFE_METHODS
    if not safe_method and not (
        csrf_cookie
        and csrf_header
        and constant_time_equal(csrf_cookie, csrf_header)
    ):
        # No matching double-submit pair arrived with this write: refuse the
        # upgrade rather than mint a session a cross-site request could use.
        return None
    issued = request.app.state.pairing.issue_new_session(
        csrf_token=csrf_cookie if not safe_method else None
    )
    expires_at = set_session_cookies(
        request, response, issued, trusted_token=raw_device
    )
    token_hash = secret_hash(issued[0])
    database.add_audit(
        "user", "auth.trusted", "ALLOW", {"method": request.method.upper()}
    )
    return {"token_hash": token_hash, "expires_at": expires_at}


def maybe_renew_session(
    request: Request, database: Database, row: Any, token_digest: str
) -> str:
    """Extend a live session transparently so a paired device needs no code.

    Renewal keeps the exact same token hash, HttpOnly/CSRF cookies and owner,
    so nothing in the auth/ownership boundary is weakened. It only runs in the
    second half of the session's lifetime, is throttled, and is hard-capped at
    ``SESSION_RENEW_ABSOLUTE_CAP_SECONDS`` from the original creation time.
    Failures are advisory: a session that cannot be renewed simply keeps its
    original expiry.
    """
    try:
        settings: Settings = request.app.state.settings
        ttl = int(settings.session_ttl_seconds)
        created = datetime.fromisoformat(row["created_at"])
        expires = datetime.fromisoformat(row["expires_at"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return str(row["expires_at"])
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    if not 0 < (now - created).total_seconds() < min(
        SESSION_RENEW_ABSOLUTE_CAP_SECONDS, ttl * 7
    ):
        return row["expires_at"]
    if (expires - now).total_seconds() > ttl / 2:
        return row["expires_at"]
    with _RENEW_LOCK:
        # ``monotonic()`` starts near zero on a fresh process. Treating a
        # missing entry as ``0.0`` therefore made the very first renewal look
        # throttled for the first hour of uptime. Only a recorded renewal may
        # suppress another one.
        last = _RENEW_THROTTLE.get(token_digest)
        if last is not None and time.monotonic() - last < SESSION_RENEW_THROTTLE_SECONDS:
            return row["expires_at"]
        _RENEW_THROTTLE[token_digest] = time.monotonic()
    # Clamp to the absolute age cap, not just the SQL guard: ``created_at >=
    # now - cap`` only proves the session is young enough *to* be renewed; the
    # new expiry still has to respect created + cap, otherwise one renewal can
    # push a session past it by almost a full ttl.
    cap_at = created + timedelta(seconds=SESSION_RENEW_ABSOLUTE_CAP_SECONDS)
    renewed_at = min(now + timedelta(seconds=ttl), cap_at)
    if renewed_at <= now:
        return row["expires_at"]
    renewed = renewed_at.isoformat()
    if database.renew_session(token_digest, renewed, SESSION_RENEW_ABSOLUTE_CAP_SECONDS):
        return renewed
    return row["expires_at"]


async def require_session(request: Request, response: Response) -> dict[str, str]:
    database: Database = request.app.state.database
    token = request.cookies.get(SESSION_COOKIE)
    token_digest = secret_hash(token) if token else None
    row = database.get_session(token_digest) if token_digest else None
    expired = False
    if row is not None:
        expires_at = datetime.fromisoformat(row["expires_at"])
        if expires_at <= datetime.now(UTC):
            database.revoke_session(token_digest)
            row = None
            expired = True
    if row is None:
        # The session is absent, unknown or expired. A device that already
        # proved ownership (pairing code or launcher handoff) re-enters here
        # without a code; logout revoked the credential it presented, so an
        # explicit sign-out still wins. Without that credential the ordinary
        # 401 — and the pairing screen — are unchanged.
        upgraded = trusted_device_upgrade(request, response)
        if upgraded is None:
            if not token:
                raise HTTPException(status_code=401, detail="Authentication required")
            if expired:
                raise HTTPException(status_code=401, detail="Session expired")
            raise HTTPException(status_code=401, detail="Session is invalid or revoked")
        token_digest = upgraded["token_hash"]
        row = database.get_session(token_digest)
        if row is None:  # pragma: no cover - a just-minted session is live
            raise HTTPException(status_code=401, detail="Session is invalid or revoked")
        expires_at = datetime.fromisoformat(upgraded["expires_at"])
    else:
        # Transparently renew the SAME session so an already-paired device
        # re-enters without typing a code. No new token, no ownership change,
        # hard age cap.
        renewed_at = maybe_renew_session(request, database, row, token_digest)
        expires_at = datetime.fromisoformat(
            renewed_at if renewed_at != row["expires_at"] else row["expires_at"]
        )
    if request.method.upper() not in _SAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
        csrf_header = request.headers.get(CSRF_HEADER, "")
        if (
            not csrf_cookie
            or not csrf_header
            or not constant_time_equal(csrf_cookie, csrf_header)
            or not constant_time_equal(secret_hash(csrf_cookie), row["csrf_hash"])
        ):
            raise HTTPException(status_code=403, detail="CSRF validation failed")
    request.state.session_token_hash = token_digest
    return {"token_hash": token_digest, "expires_at": expires_at.isoformat()}


def _is_allowed_preview_origin(origin: str) -> bool:
    parsed = urlsplit(origin)
    return (
        parsed.scheme == "https"
        and parsed.hostname is not None
        and parsed.hostname.endswith(".e2b.app")
        and bool(re.fullmatch(r"[a-zA-Z0-9.-]+\.e2b\.app", parsed.hostname))
        and parsed.path in {"", "/"}
        and not parsed.query
        and not parsed.fragment
    )


def _host_name(host_header: str) -> str | None:
    if not host_header or any(character in host_header for character in "\r\n/@?#,\t "):
        return None
    try:
        parsed = urlsplit(f"//{host_header}")
        if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            return None
        _ = parsed.port  # Reject malformed or out-of-range ports.
        hostname = parsed.hostname
        return hostname.lower().rstrip(".") if hostname else None
    except ValueError:
        return None


class BrowserSecurityMiddleware:
    """Reject non-local Host values and unexpected browser Origins; no CORS is enabled."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings
        self.allowed_origins = default_origins(settings)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        host = headers.get(b"host", b"").decode("latin1")
        host_name = _host_name(host)
        host_allowed = host_name in {"localhost", "127.0.0.1", "::1"}
        if self.settings.environment == "test" and host_name == "testserver":
            host_allowed = True
        if (
            self.settings.environment == "development"
            and self.settings.allow_preview_origin
            and host_name is not None
            and host_name.endswith(".e2b.app")
            and bool(re.fullmatch(r"[a-zA-Z0-9.-]+\.e2b\.app", host_name))
        ):
            host_allowed = True
        if not host_allowed:
            await JSONResponse({"detail": "Host is not allowed"}, status_code=421)(
                scope, receive, send
            )
            return

        origin = headers.get(b"origin", b"").decode("latin1").rstrip("/")
        if origin:
            origin_allowed = origin in self.allowed_origins
            if (
                self.settings.environment == "development"
                and self.settings.allow_preview_origin
                and _is_allowed_preview_origin(origin)
            ):
                origin_allowed = True
            if not origin_allowed:
                await JSONResponse({"detail": "Origin is not allowed"}, status_code=403)(
                    scope, receive, send
                )
                return
        elif scope.get("method", "GET").upper() not in _SAFE_METHODS:
            await JSONResponse({"detail": "Origin header is required"}, status_code=403)(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Apply conservative browser headers to API and static-shell responses."""

    _HEADERS = {
        b"content-security-policy": (
            b"default-src 'self'; base-uri 'self'; object-src 'none'; "
            b"frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
            b"style-src 'self'; script-src 'self'; connect-src 'self'; "
            b"font-src 'self'; worker-src 'self'; manifest-src 'self'"
        ),
        b"referrer-policy": b"no-referrer",
        b"x-content-type-options": b"nosniff",
        b"x-frame-options": b"DENY",
        b"x-robots-tag": b"noindex, nofollow",
        b"permissions-policy": b"camera=(), microphone=(self), geolocation=(), payment=()",
        b"cross-origin-resource-policy": b"same-origin",
    }

    def __init__(self, app: ASGIApp, settings: Settings | None = None):
        self.app = app
        self.preview_frame_allowed = bool(
            settings and settings.environment == "development" and settings.allow_preview_origin
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secure_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {key.lower() for key, _ in message.get("headers", [])}
                headers = list(message.get("headers", []))
                for key, value in self._HEADERS.items():
                    if self.preview_frame_allowed and key == b"x-frame-options":
                        continue
                    if self.preview_frame_allowed and key == b"content-security-policy":
                        value = value.replace(
                            b"frame-ancestors 'none'; ",
                            b"",
                        )
                    if key not in existing:
                        headers.append((key, value))
                path = str(scope.get("path", ""))
                is_api_response = path.startswith("/api/") or path == "/healthz"
                if is_api_response and b"cache-control" not in existing:
                    headers.append((b"cache-control", b"no-store"))
                # The dashboard is rebuilt in place: hashed assets may be cached
                # forever, but the shell must revalidate so a fresh bundle is
                # picked up instead of a stale index.html pointing at dead
                # filenames. The service worker script is never cached either.
                elif message.get("status") == 200 and b"cache-control" not in existing:
                    if path.startswith("/assets/"):
                        headers.append(
                            (b"cache-control", b"public, max-age=31536000, immutable")
                        )
                    elif (
                        path in {"/", "/index.html", "/sw.js", "/manifest.webmanifest"}
                        or path.endswith(".html")
                    ):
                        headers.append((b"cache-control", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, secure_send)


class RequestTooLarge(Exception):
    pass


class RequestSizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        declared = headers.get(b"content-length")
        if declared:
            try:
                if int(declared) > self.max_bytes:
                    await JSONResponse({"detail": "Request body is too large"}, status_code=413)(
                        scope, receive, send
                    )
                    return
            except ValueError:
                await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(
                    scope, receive, send
                )
                return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise RequestTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except RequestTooLarge:
            await JSONResponse({"detail": "Request body is too large"}, status_code=413)(
                scope, receive, send
            )


class InMemoryRateLimitMiddleware:
    """Bounded per-process write limiter for the single-user loopback runtime."""

    def __init__(self, app: ASGIApp, requests_per_minute: int):
        self.app = app
        self.limit = requests_per_minute
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method", "GET").upper() in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        if not str(scope.get("path", "")).startswith("/api/"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        address = str(client[0]) if client else "unknown"
        now = time.monotonic()
        expired = [
            key for key, entries in self._hits.items() if not entries or now - entries[-1] >= 60
        ]
        for key in expired:
            self._hits.pop(key, None)
        hits = self._hits.setdefault(address, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        self._hits.move_to_end(address)
        if len(self._hits) > 4096:
            self._hits.popitem(last=False)
        if len(hits) >= self.limit:
            await JSONResponse(
                {"detail": "Rate limit exceeded; retry shortly"},
                status_code=429,
                headers={"Retry-After": "60"},
            )(scope, receive, send)
            return
        hits.append(now)
        await self.app(scope, receive, send)
