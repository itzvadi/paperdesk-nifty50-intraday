"""INDmoney token manager. The only module that may create tokens (tests/test_scope.py enforces it).

Rules from INDmoney: one live token (a new one kills the old), at most one generation per 60 s, five wrong TOTP
codes lock the account for 15 minutes, tokens reset at 07:00 IST the next day. So: never retry a rejection,
refuse inside the windows, and serialise processes with a file lock. Secrets stay in the Keychain.
"""
import base64
import fcntl
import hashlib
import hmac
import json
import struct
import time as _time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .engine import IST

TOKEN_URL = "https://api.indmoney.com/generate/token"
S_CLIENT, S_MPIN, S_TOTP, S_TOKEN = (f"paperdesk-indmoney-{x}" for x in ("client-id", "mpin", "totp", "token"))
MIN_GAP = timedelta(seconds=60)
LOCKOUT = timedelta(minutes=15)


class TokenError(Exception):
    """Message never contains a secret."""


def totp(secret_b32: str, at: float) -> str:
    key = base64.b32decode(secret_b32.replace(" ", "").upper() + "=" * (-len(secret_b32.replace(" ", "")) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(at // 30)), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


def next_reset(now: datetime) -> datetime:
    t = now.astimezone(IST).replace(hour=7, minute=0, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def http_post(url: str, headers: dict, body: dict) -> tuple[int, dict | str]:
    req = urllib.request.Request(url, json.dumps(body).encode(), {**headers, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw, status = r.read().decode(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read().decode(errors="replace"), e.code
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw


class TokenManager:
    def __init__(self, secrets, post: Callable = http_post, state_dir: Path = Path("."),
                 now: Callable[[], datetime] = lambda: datetime.now(IST), sleep: Callable[[float], None] = _time.sleep):
        self.secrets, self.post, self.dir, self.now, self.sleep = secrets, post, Path(state_dir), now, sleep
        self.last_source = None
        self.dir.mkdir(parents=True, exist_ok=True)

    # state holds timestamps only, nothing secret
    def _state(self) -> dict:
        try:
            return json.loads((self.dir / "token-state.json").read_text())
        except (OSError, ValueError):
            return {"last_attempt": None, "last_failure": None}

    def _save_state(self, **kw) -> None:
        (self.dir / "token-state.json").write_text(json.dumps({**self._state(), **kw}))

    def _cached(self) -> tuple[str, datetime] | None:
        raw = self.secrets.get(S_TOKEN)
        if not raw:
            return None
        try:
            c = json.loads(raw)
            exp = datetime.fromisoformat(c["expires"])
            return (c["token"], exp) if exp > self.now() and c["token"] else None
        except (ValueError, KeyError, TypeError):
            return None

    def token(self) -> str:
        if c := self._cached():
            self.last_source = "cache"
            return c[0]
        with (self.dir / "token.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if c := self._cached():  # another process generated while we waited
                self.last_source = "cache"
                return c[0]
            return self._generate()

    def refresh(self) -> str:
        """Discard the cached token (the server rejected it) and generate once, under the same 60 s and lockout rules."""
        with (self.dir / "token.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.secrets.delete(S_TOKEN)
            return self._generate()

    def _generate(self) -> str:
        now, st = self.now(), self._state()
        if st.get("last_failure") and now < datetime.fromisoformat(st["last_failure"]) + LOCKOUT:
            raise TokenError("blocked: a code was rejected less than 15 minutes ago; not retrying")
        if st.get("last_attempt") and now < datetime.fromisoformat(st["last_attempt"]) + MIN_GAP:
            raise TokenError("refused: a token was requested less than 60 seconds ago")
        client, mpin, seed = (self.secrets.get(s) for s in (S_CLIENT, S_MPIN, S_TOTP))
        if not (client and mpin and seed):
            raise TokenError("secret store is missing the INDmoney client id, MPIN or TOTP secret (or access was denied)")
        at = now.timestamp()
        if at % 30 > 27:  # avoid a code that expires in flight
            wait = 30 - at % 30 + 0.5
            self.sleep(wait)
            at += wait
        self._save_state(last_attempt=now.isoformat())
        try:
            status, body = self.post(TOKEN_URL, {"x-api-key": client}, {"mpin": mpin, "totp": totp(seed, at)})
        except Exception as e:  # network trouble: not a rejection, but the 60 s gap still applies
            raise TokenError(f"token request failed: {type(e).__name__}") from None
        if status >= 400:
            self._save_state(last_failure=now.isoformat())
            raise TokenError(f"token request rejected (HTTP {status}); not retrying for 15 minutes")
        tok = body.get("token") if isinstance(body, dict) else None
        if not tok or not isinstance(tok, str):
            raise TokenError("token reply had no token field")
        exp = next_reset(now)
        ei = body.get("expires_in")
        if isinstance(ei, (int, float)) and ei > 0:
            exp = min(exp, now + timedelta(seconds=ei))
        self.secrets.set(S_TOKEN, json.dumps({"token": tok, "expires": exp.isoformat()}))
        self.last_source = "generated"
        return tok

    def status(self) -> dict:
        c = self._cached()
        return {"cached": c is not None, "expires": c[1].isoformat() if c else None,
                "last_failure": self._state().get("last_failure")}


def default_manager(state_dir: Path) -> TokenManager:
    from .secrets import default_secrets
    return TokenManager(default_secrets(state_dir), http_post, state_dir)
