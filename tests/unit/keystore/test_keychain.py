"""The Keychain adapter with a fake `security`: how a secret travels, never what it is. A real
round trip on this Mac is the `live` test at the bottom (it uses a throwaway service name)."""

from __future__ import annotations

import subprocess
import sys
import uuid
from typing import Any

import pytest

from app.keystore import Keychain, KeychainError

SECRET = "Zq9!fixture-secret_Q7"


class _Security:
    """A stand-in for the `security` command: items in a dict, every call recorded."""

    def __init__(self, fail: int | None = None) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[list[str], str | None]] = []
        self.fail = fail

    def __call__(
        self, argv: list[str], *, input: str | None = None, **_: Any
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, input))
        if self.fail is not None:
            return subprocess.CompletedProcess(argv, self.fail, "", "")
        if argv[1] == "-i":
            words = input.split('"') if input else []  # add-generic-password -a "A" -s "S" -w "W"
            self.items[(words[1], words[3])] = words[5]
            return subprocess.CompletedProcess(argv, 0, "", "")
        account, service = argv[argv.index("-a") + 1], argv[argv.index("-s") + 1]
        if argv[1] == "delete-generic-password":
            self.items.pop((account, service), None)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if (account, service) not in self.items:
            return subprocess.CompletedProcess(argv, 44, "", "")
        return subprocess.CompletedProcess(argv, 0, self.items[(account, service)] + "\n", "")


def test_a_secret_goes_in_over_stdin_never_on_the_command_line() -> None:
    fake = _Security()
    Keychain("svc", runner=fake).set("acme/external", SECRET)
    [(argv, stdin)] = fake.calls
    assert SECRET not in " ".join(argv)  # nothing for `ps` to show
    assert stdin is not None and SECRET in stdin and "-U" in stdin  # -U: replace an old one


def test_a_secret_comes_back_exactly_and_a_missing_one_is_none() -> None:
    store = Keychain("svc", runner=_Security())
    assert store.get("acme/external") is None and not store.has("acme/external")
    store.set("acme/external", SECRET)
    assert store.get("acme/external") == SECRET and store.has("acme/external")
    store.set("acme/external", SECRET + "2")  # replaced, not duplicated
    assert store.get("acme/external") == SECRET + "2"
    store.delete("acme/external")
    assert store.get("acme/external") is None
    store.delete("acme/external")  # deleting what isn't there is fine


def test_a_failure_says_what_failed_but_never_the_secret() -> None:
    store = Keychain("svc", runner=_Security(fail=1))
    with pytest.raises(KeychainError) as set_failed:
        store.set("acme/external", SECRET)
    with pytest.raises(KeychainError) as get_failed:
        store.get("acme/external")
    assert SECRET not in str(set_failed.value) and SECRET not in str(get_failed.value)
    assert "exit 1" in str(set_failed.value)


@pytest.mark.parametrize("bad", ['has"quote', "back\\slash", "line\nbreak"])
def test_what_cannot_be_quoted_is_refused_before_anything_runs(bad: str) -> None:
    fake = _Security()
    with pytest.raises(KeychainError):
        Keychain("svc", runner=fake).set("acme", bad)
    assert fake.calls == []


@pytest.mark.live
@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS Keychain")
def test_a_real_round_trip_in_a_throwaway_service() -> None:
    store = Keychain(f"TortoiseAndHire-selftest-{uuid.uuid4()}")
    try:
        store.set("tenant/site", SECRET)
        assert store.get("tenant/site") == SECRET
    finally:
        store.delete("tenant/site")
    assert store.get("tenant/site") is None
