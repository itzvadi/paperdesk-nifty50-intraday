"""Secret stores. Values are never logged or printed.

macOS uses the Keychain. An always-on Linux runner can supply the INDmoney client id,
MPIN and TOTP seed through environment variables; only the short-lived cached token is
written, to a 0600 file inside the PaperDesk data directory.
"""
import getpass
import json
import os
import re
import subprocess
import sys
from pathlib import Path


class Keychain:
    def __init__(self, account: str | None = None):
        self.account = account or os.environ.get("USER") or getpass.getuser()

    def get(self, service: str) -> str | None:
        r = subprocess.run(["security", "find-generic-password", "-a", self.account, "-s", service, "-w"],
                           capture_output=True, text=True)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    def set(self, service: str, value: str) -> None:
        r = subprocess.run(["security", "add-generic-password", "-U", "-a", self.account, "-s", service, "-w", value],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"keychain write failed for {service}")

    def delete(self, service: str) -> None:
        subprocess.run(["security", "delete-generic-password", "-a", self.account, "-s", service], capture_output=True)


def env_name(service: str) -> str:
    """paperdesk-indmoney-client-id -> PAPERDESK_SECRET_PAPERDESK_INDMONEY_CLIENT_ID."""
    return "PAPERDESK_SECRET_" + re.sub(r"[^A-Z0-9]+", "_", service.upper()).strip("_")


class EnvFileSecrets:
    """Environment first; a private JSON file only for values the desk itself caches."""

    def __init__(self, state_dir, environ=None):
        self.path = Path(state_dir) / "secrets.json"
        self.environ = os.environ if environ is None else environ

    def _file_values(self) -> dict:
        try:
            values = json.loads(self.path.read_text())
            return values if isinstance(values, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, values: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.tmp-{os.getpid()}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, json.dumps(values).encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self.path)  # atomic: a reader never sees a half-written file

    def get(self, service: str) -> str | None:
        return self.environ.get(env_name(service)) or self._file_values().get(service)

    def set(self, service: str, value: str) -> None:
        values = self._file_values()
        values[service] = value
        self._write(values)

    def delete(self, service: str) -> None:
        values = self._file_values()
        if values.pop(service, None) is None:
            return
        if values:
            self._write(values)
        else:
            self.path.unlink(missing_ok=True)


class LayeredSecrets:
    """Env/file values override only the keys they set; the fallback keeps the rest."""

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback

    def get(self, service: str) -> str | None:
        return self.primary.get(service) or self.fallback.get(service)

    def set(self, service: str, value: str) -> None:
        self.primary.set(service, value)

    def delete(self, service: str) -> None:
        self.primary.delete(service)
        self.fallback.delete(service)


def default_secrets(state_dir):
    """Keychain on macOS, with any set PAPERDESK_SECRET_* vars overriding only those keys."""
    if sys.platform == "darwin":
        return LayeredSecrets(EnvFileSecrets(state_dir), Keychain())
    return EnvFileSecrets(state_dir)
