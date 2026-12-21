"""Wildcard expansion for directory path arguments.

One rule serves every command that accepts patterns: matching walks directories
the way discovery does. It never enters hidden directories or symbolic links and
never lists anything below an experiment, damaged or not. A directory named
literally before the first wildcard is an explicit root and is used as written.

Supported syntax is ``*``, ``?``, ``[...]`` within one path component, and at most
one ``**`` component, which matches any number of directory levels including none.
Only directories match.
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
from collections.abc import Callable
from functools import cache
from pathlib import Path

from runforge.execution.discovery import DiscoveryError, is_experiment_boundary_from_names


WILDCARD_CHARACTERS = "*?["


def has_wildcard(text: str) -> bool:
    """Whether ``text`` contains pattern syntax."""
    return any(character in text for character in WILDCARD_CHARACTERS)


def expand_path_arguments(paths: tuple[Path, ...]) -> tuple[Path, ...]:
    """Expand path arguments: an existing path is used as written, otherwise a pattern is expanded.

    Raises ``ValueError`` when a pattern matches no directory, before any command acts.
    """
    selected = []
    for path in paths:
        expanded = path.expanduser()
        if not has_wildcard(str(expanded)) or _inspected_mode(expanded) is not None:
            selected.append(expanded)
            continue
        matches = expand_path_pattern(expanded)
        if not matches:
            raise ValueError(f"No directories match pattern: {path}")
        selected.extend(matches)
    return tuple(selected)


def expand_path_pattern(pattern: Path) -> list[Path]:
    """Directories matching ``pattern``, sorted; empty when nothing matches.

    Raises ``DiscoveryError`` when a directory cannot be scanned, so a partial
    selection is never mistaken for a complete one.
    """
    parts = pattern.parts
    if parts.count("**") > 1:
        raise ValueError(f"At most one ** is supported in a path pattern: {pattern}")
    base, rest = _split_literal_prefix(parts)
    try:
        if not stat.S_ISDIR(base.stat().st_mode):
            return []
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        # Keep the scan's diagnostic for a prefix that cannot be inspected.
        pass
    return sorted(_match(base, rest, cache(_children)))


def _split_literal_prefix(parts: tuple[str, ...]) -> tuple[Path, tuple[str, ...]]:
    """Leading components used as written: plain names and existing directories.

    A directory such as ``reports [2026]`` is matched literally when it exists.
    Wildcard characters in components after the first real wildcard are pattern syntax.
    """
    for index, part in enumerate(parts):
        if part == "**" or (has_wildcard(part) and not _is_directory(Path(*parts[: index + 1]))):
            return (Path(*parts[:index]) if index else Path(".")), parts[index:]
    return Path(*parts), ()


def _inspected_mode(path: Path) -> int | None:
    """File mode of ``path``, or ``None`` when it is absent or cannot be inspected.

    An inaccessible path counts as absent here: the directory scan that follows
    reports the access error before any command acts.
    """
    try:
        return path.stat().st_mode
    except (OSError, ValueError):
        return None


def _is_directory(path: Path) -> bool:
    mode = _inspected_mode(path)
    return mode is not None and stat.S_ISDIR(mode)


@cache
def _component(part: str) -> re.Pattern[str]:
    return re.compile(fnmatch.translate(part))


def _children(directory: Path) -> list[Path]:
    """Subdirectories discovery would descend into."""
    try:
        with os.scandir(directory) as scan:
            entries = list(scan)
        try:
            names = {entry.name for entry in entries if not entry.is_dir()}
        except OSError:
            # A symlink target can fail inspection even when listing children succeeds.
            pass
        else:
            if is_experiment_boundary_from_names(directory, names):
                return []
        return sorted(
            directory / entry.name
            for entry in entries
            if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
        )
    except OSError as error:
        raise DiscoveryError(f"Could not scan directory {directory}: {error}") from error


def _match(directory: Path, parts: tuple[str, ...], read_children: Callable[[Path], list[Path]]) -> set[Path]:
    children = read_children(directory)
    if not parts:
        return {directory}
    part, rest = parts[0], parts[1:]
    if part == "**":
        found = _match(directory, rest, read_children)
        for child in children:
            found |= _match(child, parts, read_children)
        return found
    matches = _component(part).match
    found = set()
    for child in children:
        if matches(child.name):
            found |= _match(child, rest, read_children)
    return found
