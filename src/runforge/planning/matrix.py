"""Deterministic validation and Cartesian expansion for parameter matrices."""

from __future__ import annotations

import itertools
import re
from collections.abc import Mapping, Sequence

from runforge.schemas.validation import JsonScalar, is_json_scalar, json_scalar_text


_PARAMETER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class MatrixError(ValueError):
    """Raised when a parameter matrix cannot be expanded deterministically."""


def expand_matrix(matrix: Mapping[str, Sequence[object]]) -> tuple[dict[str, JsonScalar], ...]:
    """Return combinations ordered by sorted keys and each axis's input order."""
    if not isinstance(matrix, Mapping) or not matrix:
        raise MatrixError("parameter matrix must be a non-empty mapping")
    if not all(isinstance(key, str) for key in matrix):
        raise MatrixError("parameter matrix keys must be strings")
    normalized: list[tuple[str, tuple[JsonScalar, ...]]] = []
    for key in sorted(matrix):
        if not _PARAMETER_PATTERN.fullmatch(key):
            raise MatrixError(f"Invalid matrix parameter name: {key!r}")
        if key in {"ARTIFACT_DIR", "INPUT_DIR"}:
            raise MatrixError(f"{key} is reserved by RunForge")
        raw_values = matrix[key]
        if isinstance(raw_values, (str, bytes)) or not isinstance(raw_values, Sequence):
            raise MatrixError(f"Matrix parameter {key!r} must contain an array of values")
        values = tuple(_parameter_value(value, key) for value in raw_values)
        if not values:
            raise MatrixError(f"Matrix parameter {key!r} must contain at least one value")
        normalized.append((key, values))
    keys = tuple(key for key, _values in normalized)
    products = itertools.product(*(values for _key, values in normalized))
    return tuple(dict(zip(keys, values, strict=True)) for values in products)


def parameter_text(value: JsonScalar) -> str:
    """Return the deterministic command-placeholder representation of one scalar."""
    return json_scalar_text(value)


def _parameter_value(value: object, key: str) -> JsonScalar:
    if is_json_scalar(value):
        return value
    if isinstance(value, float):
        raise MatrixError(f"Matrix parameter {key!r} contains a non-finite float")
    raise MatrixError(f"Matrix parameter {key!r} values must be strings, numbers, or booleans")
