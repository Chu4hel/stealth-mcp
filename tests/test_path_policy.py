from __future__ import annotations

import os
from pathlib import Path

import pytest

from browser_stealth_mcp.browser.path_policy import PathPolicy
from browser_stealth_mcp.core.errors import BrowserMcpError


def test_resolve_input_returns_canonical_normcase_path(tmp_path: Path) -> None:
    root = tmp_path / "files"
    root.mkdir()
    source = root / "MiXeD.txt"
    source.write_bytes(b"12345")
    policy = PathPolicy([root], max_bytes=5)

    resolved = policy.resolve_input(source)

    assert resolved == Path(os.path.normcase(str(source.resolve())))
    assert resolved.read_bytes() == b"12345"


def test_resolve_input_rejects_missing_directory_and_oversize(tmp_path: Path) -> None:
    root = tmp_path / "files"
    root.mkdir()
    source = root / "large.bin"
    source.write_bytes(b"123456")
    policy = PathPolicy([root], max_bytes=5)

    with pytest.raises(BrowserMcpError, match="превыш"):
        policy.resolve_input(source)
    with pytest.raises(BrowserMcpError):
        policy.resolve_input(root)
    with pytest.raises(BrowserMcpError):
        policy.resolve_input(root / "missing.txt")


def test_resolve_input_rejects_empty_roots_and_traversal(tmp_path: Path) -> None:
    root = tmp_path / "files"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(BrowserMcpError, match="пуст"):
        PathPolicy([], max_bytes=10).resolve_input(outside)
    with pytest.raises(BrowserMcpError, match="вне"):
        PathPolicy([root], max_bytes=10).resolve_input(root / ".." / outside.name)
    with pytest.raises(BrowserMcpError):
        PathPolicy([root], max_bytes=10).resolve_input("")


def test_resolve_input_rejects_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "files"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = root / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"Создание символьных ссылок недоступно: {exc}")
    policy = PathPolicy([root], max_bytes=100)

    with pytest.raises(BrowserMcpError, match="вне"):
        policy.resolve_input(link)


def test_resolve_output_sanitizes_name_without_creating_files(tmp_path: Path) -> None:
    directory = tmp_path / "downloads"
    policy = PathPolicy([], max_bytes=100)

    resolved = policy.resolve_output("bad:name?.txt", directory)

    assert resolved.name == "bad_name_.txt"
    assert resolved.parent == Path(os.path.normcase(str(directory.resolve())))
    assert not directory.exists()


@pytest.mark.parametrize(
    "name",
    ["../escape.txt", "..\\escape.txt", "/tmp/escape.txt", "C:\\temp\\escape.txt", ".", ".."],
)
def test_resolve_output_rejects_paths_and_traversal(tmp_path: Path, name: str) -> None:
    with pytest.raises(BrowserMcpError):
        PathPolicy([], max_bytes=100).resolve_output(name, tmp_path / "downloads")


def test_resolve_output_handles_windows_reserved_name(tmp_path: Path) -> None:
    resolved = PathPolicy([], max_bytes=100).resolve_output("CON.txt", tmp_path)

    assert resolved.name == os.path.normcase("_CON.txt")


def test_resolve_output_rejects_symlink_escape_and_oversize(tmp_path: Path) -> None:
    directory = tmp_path / "downloads"
    directory.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = directory / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"Создание символьных ссылок недоступно: {exc}")
    policy = PathPolicy([], max_bytes=5)

    with pytest.raises(BrowserMcpError, match="вне"):
        policy.resolve_output(link.name, directory)
    existing = directory / "existing.txt"
    existing.write_bytes(b"123456")
    with pytest.raises(BrowserMcpError, match="превыш"):
        policy.resolve_output(existing.name, directory)


def test_path_policy_validates_max_bytes() -> None:
    with pytest.raises(BrowserMcpError):
        PathPolicy([], max_bytes=0)
