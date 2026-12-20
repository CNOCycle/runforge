"""One-pass rendering for format-preserving UTF-8 text templates."""

from __future__ import annotations

import re
from collections.abc import Mapping

from runforge.schemas.validation import PLACEHOLDER_PATTERN, JsonScalar, is_json_scalar, json_scalar_text


class TextTemplateError(ValueError):
    """Raised when a text template cannot be rendered safely."""


def render_text_template(content: str, replacements: Mapping[str, object]) -> str:
    """Render known JSON scalar placeholders without changing surrounding text."""
    if not isinstance(content, str):
        raise TextTemplateError("text template content must be UTF-8 text")
    values = normalize_replacements(
        replacements,
        label="text placeholder",
        error_type=TextTemplateError,
        value_description="strings, numbers, or booleans",
    )
    return render_with_replacements(content, values)


def normalize_replacements(
    values: Mapping[str, object],
    *,
    label: str,
    error_type: type[ValueError],
    value_description: str,
) -> dict[str, JsonScalar]:
    """Return a copied mapping of brace-safe names to finite JSON scalars.

    Each caller supplies its own error type and diagnostic wording.
    """
    if not isinstance(values, Mapping):
        raise error_type(f"{label} values must be a mapping")
    normalized: dict[str, JsonScalar] = {}
    for key, value in values.items():
        if not isinstance(key, str) or not key or not PLACEHOLDER_PATTERN.fullmatch(f"{{{key}}}"):
            raise error_type(f"{label} names must be non-empty brace-safe strings")
        if not is_json_scalar(value):
            raise error_type(f"{label} values must be {value_description}")
        normalized[key] = value
    return normalized


def render_with_replacements(content: str, replacements: Mapping[str, JsonScalar]) -> str:
    """Substitute an already validated replacement mapping in one pass."""

    def replacement_text(match: re.Match[str]) -> str:
        key = match.group(1)
        try:
            value = replacements[key]
        except KeyError as error:
            raise TextTemplateError(f"unknown text placeholder: {key}") from error
        return json_scalar_text(value)

    return PLACEHOLDER_PATTERN.sub(replacement_text, content)
