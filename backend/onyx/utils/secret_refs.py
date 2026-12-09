"""Secret references: a stored value that points at a secret instead of holding it.

A connector credential value, an LLM provider API key or a Slack bot token may
be stored as ``secretref:env:<NAME>`` or ``secretref:file:<path>``. The secret
is read from the process environment or from a mounted file each time the value
is used, so a key that infrastructure provisions (e.g. a Kubernetes secret)
never reaches the database.

Reading an arbitrary variable or file would let anyone who can save a
credential send e.g. the database password to a host they choose, so:

- references are off unless ``ENABLE_SECRET_REFS=true``;
- variable names must start with ``ONYX_SECRET_REF_``;
- files must resolve (symlinks followed) under ``SECRET_REF_FILE_DIR``;
- only admins may store a new reference (enforced by the write paths).
"""

import os
import re
from typing import Any

from onyx.configs.app_configs import ENABLE_SECRET_REFS, SECRET_REF_FILE_DIR

SECRET_REF_PREFIX = "secretref:"
SECRET_REF_ENV_NAME_PREFIX = "ONYX_SECRET_REF_"

_ENV_KIND = "env:"
_FILE_KIND = "file:"
_ENV_NAME_RE = re.compile(rf"^{SECRET_REF_ENV_NAME_PREFIX}[A-Za-z0-9_]+$")


class SecretRefError(ValueError):
    """A secret reference that is malformed, not allowed, or cannot be read.

    The message names the reference, never a secret value."""


def is_secret_ref(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(SECRET_REF_PREFIX)


def collect_secret_refs(value: Any) -> set[str]:
    """Every reference string in ``value``, walking nested dicts and lists."""
    if is_secret_ref(value):
        return {value}
    if isinstance(value, dict):
        return set().union(*(collect_secret_refs(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(collect_secret_refs(item) for item in value))
    return set()


def contains_secret_ref(value: Any) -> bool:
    return bool(collect_secret_refs(value))


def validate_secret_ref(ref: str) -> None:
    """Raises ``SecretRefError`` unless ``ref`` is enabled, well formed and
    inside the allowlist. Does not check that the secret exists."""
    if not ENABLE_SECRET_REFS:
        raise SecretRefError(
            f"Secret reference {ref!r} cannot be used: secret references are "
            "disabled (set ENABLE_SECRET_REFS=true)."
        )
    target = ref[len(SECRET_REF_PREFIX) :]
    if target.startswith(_ENV_KIND):
        if not _ENV_NAME_RE.match(target[len(_ENV_KIND) :]):
            raise SecretRefError(
                f"Secret reference {ref!r} is not allowed: environment variable "
                f"names must start with {SECRET_REF_ENV_NAME_PREFIX} and contain "
                "only letters, digits and underscores."
            )
    elif target.startswith(_FILE_KIND):
        _allowed_file_path(ref, target[len(_FILE_KIND) :])
    else:
        raise SecretRefError(
            f"Secret reference {ref!r} is malformed: use "
            f"{SECRET_REF_PREFIX}{_ENV_KIND}<NAME> or "
            f"{SECRET_REF_PREFIX}{_FILE_KIND}<path>."
        )


def _allowed_file_path(ref: str, path: str) -> str:
    base_dir = os.path.realpath(SECRET_REF_FILE_DIR)
    if not os.path.isabs(path):
        raise SecretRefError(f"Secret reference {ref!r} must use an absolute path.")
    real_path = os.path.realpath(path)
    if os.path.commonpath([base_dir, real_path]) != base_dir or real_path == base_dir:
        raise SecretRefError(
            f"Secret reference {ref!r} is not allowed: files must be under "
            f"{SECRET_REF_FILE_DIR}."
        )
    return real_path


def _resolve_one(ref: str) -> str:
    validate_secret_ref(ref)
    target = ref[len(SECRET_REF_PREFIX) :]
    if target.startswith(_ENV_KIND):
        secret = os.environ.get(target[len(_ENV_KIND) :])
    else:
        real_path = _allowed_file_path(ref, target[len(_FILE_KIND) :])
        try:
            with open(real_path, encoding="utf-8") as secret_file:
                secret = secret_file.read()
        except OSError as e:
            raise SecretRefError(
                f"Secret reference {ref!r} cannot be read: {e.strerror}."
            ) from None
        # Secret files are usually written with a trailing newline.
        secret = secret.removesuffix("\n").removesuffix("\r")
    if not secret:
        raise SecretRefError(f"Secret reference {ref!r} points at no value.")
    return secret


def resolve_secret_refs(value: Any) -> Any:
    """``value`` with every reference string replaced by its secret.

    Walks nested dicts and lists, returns a new object when something was
    replaced and ``value`` itself otherwise. Raises ``SecretRefError`` for a
    reference that is disabled, not allowed, or cannot be read."""
    if is_secret_ref(value):
        return _resolve_one(value)
    if isinstance(value, dict):
        if not contains_secret_ref(value):
            return value
        return {key: resolve_secret_refs(item) for key, item in value.items()}
    if isinstance(value, list):
        if not contains_secret_ref(value):
            return value
        return [resolve_secret_refs(item) for item in value]
    return value
