"""Read and validate `profile.yml` from the private directory (ADR-0014).

    loaded = load_profile("~/Documents/TortoiseAndHire-private")
    loaded.profile.personal.first_name
    loaded.unknown_fields        # ("links.google_scholar", ...)
    loaded.resume_path("ml")     # absolute Path, checked to exist

Privacy rule: nothing raised or returned here ever contains a profile *value* -
errors and reports name fields (`personal.email`) and resume keys (`ml`), never
what's in them, because they can end up in logs and terminal scrollback.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from app.core.errors import ConfigError
from app.profile.model import OPTIONAL_MARK, Profile

PROFILE_FILENAME = "profile.yml"
# A string containing this is a placeholder the user hasn't filled in yet.
UNKNOWN_MARKER = "___"


class ProfileError(ConfigError):
    """profile.yml is missing, unreadable, or invalid. Messages name fields, never values."""


@dataclass(frozen=True)
class LoadedProfile:
    profile: Profile
    base_dir: Path
    # Dotted paths of every field that is unknown (`___` or absent), in file order.
    unknown_fields: tuple[str, ...]
    # Non-fatal problems worth fixing, e.g. two resume keys pointing at identical files.
    warnings: tuple[str, ...]

    def document_path(self, name: str) -> Path | None:
        """Absolute path of a document the profile lists (`transcript`), or None if it has none."""
        relative = getattr(self.profile.documents, name, None)
        return _document(self.base_dir, name, relative) if relative else None

    def resume_path(self, key: str) -> Path:
        """Absolute path of a resume by key (`sde`, `ml`, `cv`, `research`, `master`)."""
        return _resolve_inside(self.base_dir, self.profile.resumes.by_key()[key], key)


def _document(self_base: Path, name: str, relative: str) -> Path:
    candidate = (self_base / relative).resolve()
    if not candidate.is_relative_to(self_base):
        raise ProfileError(f"documents.{name}: path must stay inside the private directory")
    if not candidate.is_file():
        raise ProfileError(f"documents.{name}: file not found")
    return candidate


def load_profile(private_dir: str | Path) -> LoadedProfile:
    base_dir = Path(private_dir).expanduser().resolve()
    path = base_dir / PROFILE_FILENAME
    if not path.is_file():
        raise ProfileError(
            f"no {PROFILE_FILENAME} in {base_dir} (set TORTOISEANDHIRE_PRIVATE_DIR?)"
        )

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark is not None else ""
        raise ProfileError(f"{PROFILE_FILENAME} is not valid YAML{where}") from None
    if not isinstance(raw, dict):
        raise ProfileError(f"{PROFILE_FILENAME}: expected a mapping at the top level")

    try:
        profile = Profile.model_validate(_blank_unknowns(raw))
    except ValidationError as exc:
        raise ProfileError(_describe(exc)) from None

    resume_files = {
        key: _resolve_inside(base_dir, rel, key) for key, rel in profile.resumes.by_key().items()
    }
    loaded = LoadedProfile(
        profile=profile,
        base_dir=base_dir,
        unknown_fields=tuple(_unknown_paths(profile)),
        warnings=tuple(_duplicate_resume_warnings(resume_files)),
    )
    for name in ("transcript",):  # a listed document that is not there is an error now, not at 3 AM
        loaded.document_path(name)
    return loaded


def _blank_unknowns(value: Any) -> Any:
    """Replace every `___` placeholder string with None, recursively. Inside a
    list (a dropdown fallback order) a placeholder item is dropped instead."""
    if isinstance(value, str):
        return None if UNKNOWN_MARKER in value else value
    if isinstance(value, dict):
        return {k: _blank_unknowns(v) for k, v in value.items()}
    if isinstance(value, list):
        return [
            _blank_unknowns(v) for v in value if not (isinstance(v, str) and UNKNOWN_MARKER in v)
        ]
    return value


def _describe(exc: ValidationError) -> str:
    """One line per problem, location + reason only - never the offending input."""
    lines = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = ".".join(f"[{part}]" if isinstance(part, int) else str(part) for part in err["loc"])
        lines.append(f"  {loc.replace('.[', '[')}: {err['msg']}")
    return f"{PROFILE_FILENAME} is invalid:\n" + "\n".join(lines)


def _unknown_paths(model: BaseModel, prefix: str = "") -> Iterator[str]:
    for name, info in type(model).model_fields.items():
        value = getattr(model, name)
        path = f"{prefix}{name}"
        if value is None:
            extra = info.json_schema_extra
            if not (isinstance(extra, dict) and extra.get(OPTIONAL_MARK)):
                yield path
        elif isinstance(value, BaseModel):
            yield from _unknown_paths(value, f"{path}.")
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, BaseModel):
                    yield from _unknown_paths(item, f"{path}[{i}].")


def _resolve_inside(base_dir: Path, relative: str, key: str) -> Path:
    candidate = (base_dir / relative).resolve()
    if not candidate.is_relative_to(base_dir):
        raise ProfileError(f"resumes.{key}: path must stay inside the private directory")
    if not candidate.is_file():
        raise ProfileError(f"resumes.{key}: file not found")
    return candidate


def _duplicate_resume_warnings(files: dict[str, Path]) -> Iterator[str]:
    by_digest: dict[str, list[str]] = {}
    for key, path in files.items():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        by_digest.setdefault(digest, []).append(key)
    for keys in by_digest.values():
        if len(keys) > 1:
            yield f"resumes {', '.join(keys)} are identical files"
