"""macOS Keychain access through the `security` CLI. Values are never logged or printed."""
import getpass
import os
import subprocess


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
