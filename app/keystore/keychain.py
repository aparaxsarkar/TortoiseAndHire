"""The macOS Keychain as a `SecretStore` (roadmap 3.8).

One generic-password item per account name under one service name. A secret goes in through
`security -i`'s standard input - not as an argument, which any process could read from the
process list - and the secret's text is never part of an error message or a log line.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from typing import Any

SERVICE = "TortoiseAndHire"
_NOT_FOUND = 44  # `security`'s exit code for "the specified item could not be found"
# `security -i` reads shell-like command lines; these cannot be written inside its quotes
_UNQUOTABLE = re.compile(r"[\"\\\n\r\x00]")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class KeychainError(RuntimeError):
    """The Keychain refused or couldn't be reached. Carries no secret."""


class Keychain:
    def __init__(self, service: str = SERVICE, *, runner: Runner = subprocess.run) -> None:
        self._service = service
        self._run = runner

    def _security(self, *args: str, stdin: str | None = None) -> Any:
        return self._run(
            ["security", *args],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def set(self, account: str, secret: str) -> None:
        """Store (or replace) the secret for this account."""
        if _UNQUOTABLE.search(secret) or _UNQUOTABLE.search(account):
            raise KeychainError("a quote, backslash or line break can't be stored")
        command = f'add-generic-password -a "{account}" -s "{self._service}" -w "{secret}" -U\n'
        done = self._security("-i", stdin=command)
        if done.returncode != 0:
            raise KeychainError(f"the Keychain didn't store it (security exit {done.returncode})")

    def get(self, account: str) -> str | None:
        """The secret, or None when there isn't one."""
        done = self._security("find-generic-password", "-a", account, "-s", self._service, "-w")
        if done.returncode == _NOT_FOUND:
            return None
        if done.returncode != 0:
            raise KeychainError(f"the Keychain couldn't be read (security exit {done.returncode})")
        return str(done.stdout).rstrip("\n")

    def has(self, account: str) -> bool:
        return self.get(account) is not None

    def delete(self, account: str) -> None:
        done = self._security("delete-generic-password", "-a", account, "-s", self._service)
        if done.returncode not in (0, _NOT_FOUND):
            raise KeychainError(
                f"the Keychain couldn't delete it (security exit {done.returncode})"
            )
