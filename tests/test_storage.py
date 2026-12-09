"""``gadi.storage_for``, with made-up links: the tests do not run on Gadi."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pbspy.gadi import storage_for

LINKS = {
    "/scratch/ab01/in/block0.nc": "/g/data/cd02/ct/block0.nc",
    "/home/me/data": "/g/data/ab01/me",
}


@pytest.fixture(autouse=True)
def links(monkeypatch: pytest.MonkeyPatch) -> None:
    def realpath(path: str | os.PathLike[str]) -> str:
        absolute = os.path.abspath(path)
        return LINKS.get(absolute, absolute)

    monkeypatch.setattr(os.path, "realpath", realpath)


@pytest.mark.parametrize(
    ("paths", "storage"),
    [
        ([], ""),
        (["/g/data/ab01/x"], "gdata/ab01"),
        (["/g/data/ab01"], "gdata/ab01"),
        ([Path("/scratch/ab01/x")], "scratch/ab01"),
        # in the order given, without duplicates
        (["/scratch/cd02/x", "/g/data/ab01/y", "/scratch/cd02/z"], "scratch/cd02+gdata/ab01"),
        # other filesystems, and not in a project
        (["/home/me/x", "/tmp", "/", "/g/data", "/scratch", "/g/other/ab01"], ""),
        ([None, "", "/g/data/ab01/x"], "gdata/ab01"),
        # a link and its target
        (["/scratch/ab01/in/block0.nc"], "scratch/ab01+gdata/cd02"),
        (["/home/me/data"], "gdata/ab01"),
        (["/g/data/ab01/../cd02/x"], "gdata/cd02"),
    ],
)
def test_storage_for_paths(paths: list[str | Path | None], storage: str) -> None:
    assert storage_for(*paths) == storage


def test_storage_for_extra() -> None:
    assert storage_for("/g/data/ab01/x", extra="massdata/ab01+gdata/ab01") == "gdata/ab01+massdata/ab01"
    assert storage_for(extra="gdata/ab01+scratch/ab01") == "gdata/ab01+scratch/ab01"
    assert storage_for("/g/data/ab01/x", extra="") == "gdata/ab01"


def test_storage_for_relative_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "getcwd", lambda: "/scratch/ab01/work")
    assert storage_for("out.zarr") == "scratch/ab01"
