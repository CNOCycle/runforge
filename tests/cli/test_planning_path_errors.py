"""Planning and onstart report unusable path arguments as errors, not tracebacks."""

from __future__ import annotations

import os
import sys

import pytest

from runforge.cli import main
from tests.support import create_git_repository, git


CLI_ERROR = 2
COMMAND = ["--", sys.executable, "-c", "pass"]

unsearchable = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can search a directory without permission"
)


@pytest.fixture
def paths(tmp_path):
    """A Git repository, a plain source directory, a symbolic link loop and a regular file."""
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "data.txt").write_text("x\n")
    regular = tmp_path / "regular"
    regular.write_text("x\n")
    repository = create_git_repository(tmp_path / "source", {"train.py": "pass\n"})
    return {
        "repository": repository,
        "band": git(repository, "symbolic-ref", "--short", "HEAD").strip(),
        "plain": plain,
        "loop": loop,
        "regular": regular,
        "out": tmp_path / "out",
    }


def _names(paths):
    return {name: str(path) for name, path in paths.items()}


def _arguments(template, paths):
    return [part.format(**_names(paths)) for part in template]


def _expect_error(capsys, arguments, message, out_dir):
    assert main(arguments) == CLI_ERROR
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert captured.err.startswith(f"error: {message}")
    assert not out_dir.exists() or not any(out_dir.rglob("config.json"))


PINNED = ["--source-mode", "pinned-git", "--commit", "HEAD"]
VERIFIED = ["--source-mode", "verified-directory"]
SNAPSHOT = ["--source-mode", "directory-snapshot"]


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (["plan", "--source-path", "{loop}"], "Git source path cannot be resolved: {loop}: "),
        (["plan", "--source-path", "{loop}/child"], "Git source path cannot be resolved: {loop}/child: "),
        (
            ["plan", "--source-path", "{repository}", "--out-dir", "{loop}"],
            "Output directory cannot be resolved: {loop}: ",
        ),
        (
            ["launch", "--source-path", "{repository}", "--out-dir", "{loop}"],
            "Output directory cannot be resolved: {loop}: ",
        ),
        (
            ["plan", *PINNED, "--source-path", "{loop}", "--out-dir", "{out}"],
            "Pinned Git repository cannot be resolved: {loop}: ",
        ),
        (
            ["plan", *PINNED, "--source-path", "{repository}", "--patch", "{loop}", "--out-dir", "{out}"],
            "Pinned Git patch cannot be resolved: {loop}: ",
        ),
        (
            ["plan", *PINNED, "--source-path", "{repository}", "--out-dir", "{loop}"],
            "Output directory cannot be resolved: {loop}: ",
        ),
        (
            ["plan", *VERIFIED, "--source-path", "{plain}", "--out-dir", "{loop}"],
            "Output directory cannot be resolved: {loop}: ",
        ),
        (
            ["plan", *SNAPSHOT, "--source-path", "{plain}", "--out-dir", "{loop}"],
            "Output directory cannot be resolved: {loop}: ",
        ),
        (
            ["plan", "--source-path", "{repository}", "--out-dir", "{regular}"],
            "Could not create output directory {regular}/{band}: ",
        ),
        (
            ["plan", *VERIFIED, "--source-path", "{plain}", "--out-dir", "{regular}"],
            "Could not create output directory {regular}/verified: ",
        ),
    ],
)
def test_plan_reports_an_unusable_path_argument(paths, capsys, template, message):
    _expect_error(capsys, _arguments(template, paths) + COMMAND, message.format(**_names(paths)), paths["out"])


def test_matrix_reports_an_unusable_output_directory(paths, tmp_path, capsys):
    matrix = tmp_path / "matrix.json"
    matrix.write_text('{"SEED": [1, 2]}')
    arguments = ["plan", "--matrix", str(matrix), "--source-path", str(paths["repository"]), "--out-dir"]
    _expect_error(
        capsys,
        [*arguments, str(paths["loop"]), *COMMAND],
        f"Output directory cannot be resolved: {paths['loop']}: ",
        paths["out"],
    )


@unsearchable
@pytest.mark.parametrize(
    ("template", "message"),
    [
        (["plan", "--source-path", "{blocked}/inner"], "Git source path cannot be accessed: {blocked}/inner: "),
        (
            ["plan", *PINNED, "--source-path", "{blocked}/inner", "--out-dir", "{out}"],
            "Git source path cannot be accessed: {blocked}/inner: ",
        ),
        (
            ["plan", "--source-path", "{repository}", "--out-dir", "{blocked}/inner"],
            "Could not create output directory {blocked}/inner/{band}: ",
        ),
        (
            ["plan", *VERIFIED, "--source-path", "{blocked}/inner", "--out-dir", "{out}"],
            "Verified-directory source cannot be accessed: {blocked}/inner: ",
        ),
        (
            ["plan", *SNAPSHOT, "--source-path", "{blocked}/inner", "--out-dir", "{out}"],
            "Directory-snapshot source cannot be accessed: {blocked}/inner: ",
        ),
        (
            ["plan", *VERIFIED, "--source-path", "{plain}", "--out-dir", "{blocked}/inner"],
            "Could not create output directory {blocked}/inner/verified: ",
        ),
        (
            ["plan", "--source-path", "{repository}", "--out-dir", "{out}", "--input-tree", "{blocked}/inner"],
            "Input tree cannot be accessed: {blocked}/inner: ",
        ),
    ],
)
def test_plan_reports_a_path_below_an_unsearchable_directory(paths, tmp_path, capsys, template, message):
    blocked = tmp_path / "blocked"
    (blocked / "inner").mkdir(parents=True)
    paths = {**paths, "blocked": blocked}
    arguments = _arguments(template, paths) + COMMAND
    blocked.chmod(0)
    try:
        _expect_error(capsys, arguments, message.format(**_names(paths)), paths["out"])
    finally:
        blocked.chmod(0o700)


@unsearchable
def test_plan_reports_a_read_only_band_directory_and_leaves_no_partial_plan(paths, capsys):
    band = paths["out"] / paths["band"]
    band.mkdir(parents=True)
    band.chmod(0o500)
    try:
        _expect_error(
            capsys,
            ["plan", "--source-path", str(paths["repository"]), "--out-dir", str(paths["out"]), *COMMAND],
            "Could not publish experiment ",
            paths["out"],
        )
        assert list(band.iterdir()) == []
    finally:
        band.chmod(0o700)


@unsearchable
def test_plan_reports_an_unsearchable_band_directory(paths, capsys):
    band = paths["out"] / paths["band"]
    band.mkdir(parents=True)
    band.chmod(0)
    try:
        _expect_error(
            capsys,
            ["plan", "--source-path", str(paths["repository"]), "--out-dir", str(paths["out"]), *COMMAND],
            f"Could not inspect output directory {band}: ",
            paths["out"],
        )
    finally:
        band.chmod(0o700)


@unsearchable
def test_plan_refuses_an_input_tree_with_an_unreadable_directory(paths, tmp_path, capsys):
    tree = tmp_path / "tree"
    (tree / "hidden").mkdir(parents=True)
    (tree / "visible.txt").write_text("a\n")
    (tree / "hidden" / "skipped.txt").write_text("b\n")
    (tree / "hidden").chmod(0)
    arguments = ["plan", "--source-path", str(paths["repository"]), "--out-dir", str(paths["out"])]
    try:
        _expect_error(
            capsys,
            [*arguments, "--input-tree", str(tree), *COMMAND],
            f"Could not read input tree directory {tree / 'hidden'}: ",
            paths["out"],
        )
    finally:
        (tree / "hidden").chmod(0o700)


@unsearchable
def test_plan_reports_an_input_tree_entry_it_cannot_inspect(paths, tmp_path, capsys):
    tree = tmp_path / "tree"
    (tree / "listed").mkdir(parents=True)
    (tree / "listed" / "data.txt").write_text("a\n")
    (tree / "listed").chmod(0o400)
    arguments = ["plan", "--source-path", str(paths["repository"]), "--out-dir", str(paths["out"])]
    try:
        _expect_error(
            capsys,
            [*arguments, "--input-tree", str(tree), *COMMAND],
            "Could not inspect input tree entry listed/data.txt: ",
            paths["out"],
        )
    finally:
        (tree / "listed").chmod(0o700)


@unsearchable
def test_onstart_reports_a_report_root_it_cannot_lock(tmp_path, capsys):
    root = tmp_path / "reports"
    root.mkdir()
    root.chmod(0o500)
    try:
        assert main(["onstart", "--single-node", str(root)]) == CLI_ERROR
    finally:
        root.chmod(0o700)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert f"error: Could not open the onstart lock {root / '.onstart.lock'}: " in captured.err


@unsearchable
def test_onstart_reports_a_report_root_below_an_unsearchable_directory(tmp_path, capsys):
    blocked = tmp_path / "blocked"
    (blocked / "reports").mkdir(parents=True)
    blocked.chmod(0)
    try:
        assert main(["onstart", "--single-node", str(blocked / "reports")]) == CLI_ERROR
    finally:
        blocked.chmod(0o700)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert f"error: Report root cannot be accessed: {blocked / 'reports'}: " in captured.err
