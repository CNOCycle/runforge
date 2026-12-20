"""Shared validation helpers for strict RunForge JSON schemas."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, TypeGuard


JsonScalar = str | int | float | bool
PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]+)\}")


def is_json_scalar(value: object) -> TypeGuard[JsonScalar]:
    """Check the scalar types supported by RunForge's parameters."""
    return isinstance(value, (str, int)) or (isinstance(value, float) and math.isfinite(value))


def json_scalar_text(value: JsonScalar) -> str:
    """Convert a scalar to text for substitution."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def require_text(value: Any, context: str, error_type: type[ValueError]) -> str:
    """Return a non-empty string or raise the caller's schema error."""
    if not isinstance(value, str) or not value.strip():
        raise error_type(f"{context} must be a non-empty string")
    return value


def require_safe_relative_posix_path(value: Any, context: str, error_type: type[ValueError]) -> str:
    """Return a normalized, portable relative POSIX path."""
    path = require_text(value, context, error_type)
    error_message = f"{context} must use a safe relative POSIX path"
    if "\x00" in path or "\\" in path:
        raise error_type(error_message)
    posix_path = PurePosixPath(path)
    windows_path = PureWindowsPath(path)
    if (
        posix_path.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or path != posix_path.as_posix()
        or any(part in {".", ".."} for part in posix_path.parts)
    ):
        raise error_type(error_message)
    return path


def require_object(value: Any, context: str, error_type: type[ValueError]) -> Mapping[str, Any]:
    """Return a JSON-object-like mapping or raise the caller's schema error."""
    if not isinstance(value, Mapping):
        raise error_type(f"{context} must be a JSON object")
    return value


def require_exact_fields(
    data: Mapping[str, Any],
    expected: set[str],
    context: str,
    error_type: type[ValueError],
) -> None:
    """Reject missing or unknown fields in a strict JSON object."""
    unknown = sorted(set(data) - expected)
    missing = sorted(expected - set(data))
    if unknown:
        raise error_type(f"Unknown {context} field(s): {', '.join(unknown)}")
    if missing:
        raise error_type(f"Missing {context} field(s): {', '.join(missing)}")


def require_string_mapping(value: Any, context: str, error_type: type[ValueError]) -> dict[str, str]:
    """Return a copied non-empty-string-to-string mapping."""
    if not isinstance(value, Mapping):
        raise error_type(f"{context} must map non-empty strings to strings")
    result = dict(value)
    if not all(isinstance(key, str) and key and isinstance(item, str) for key, item in result.items()):
        raise error_type(f"{context} must map non-empty strings to strings")
    return result


def require_json_scalar_mapping(
    value: Any,
    context: str,
    error_type: type[ValueError],
) -> dict[str, JsonScalar]:
    """Return a copied mapping of names to finite JSON scalar values."""
    if not isinstance(value, Mapping):
        raise error_type(f"{context} must map non-empty strings to JSON scalar values")
    result = dict(value)
    for key, item in result.items():
        if not isinstance(key, str) or not key or not is_json_scalar(item):
            raise error_type(f"{context} must map non-empty strings to JSON scalar values")
    return result
