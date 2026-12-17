"""Atomic writes for WriteFile and EditFile."""

from __future__ import annotations

import stat

from toddler.tools.builtin import files
from toddler.tools.builtin.files import EditFile, WriteFile


def _only_file(directory) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


async def test_write_file_replaces_and_preserves_mode(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o640)

    result = await WriteFile().execute(
        file_path=str(path), content="new\n",
    )

    assert result.success
    assert path.read_text(encoding="utf-8") == "new\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert _only_file(tmp_path) == ["a.txt"]


async def test_edit_file_replaces_and_preserves_mode(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("old value\n", encoding="utf-8")
    path.chmod(0o600)

    result = await EditFile().execute(
        file_path=str(path),
        old_string="old",
        new_string="new",
    )

    assert result.success
    assert path.read_text(encoding="utf-8") == "new value\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert _only_file(tmp_path) == ["a.txt"]


async def test_failed_replace_keeps_original_and_cleans_temp(
    tmp_path, monkeypatch,
):
    path = tmp_path / "a.txt"
    path.write_text("keep\n", encoding="utf-8")

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(files.os, "replace", fail_replace)

    write_result = await WriteFile().execute(
        file_path=str(path), content="lost\n",
    )
    assert not write_result.success
    assert "replace failed" in (write_result.error or "")
    assert path.read_text(encoding="utf-8") == "keep\n"
    assert _only_file(tmp_path) == ["a.txt"]

    edit_result = await EditFile().execute(
        file_path=str(path),
        old_string="keep",
        new_string="lost",
    )
    assert not edit_result.success
    assert "replace failed" in (edit_result.error or "")
    assert path.read_text(encoding="utf-8") == "keep\n"
    assert _only_file(tmp_path) == ["a.txt"]


async def test_failed_new_file_write_leaves_no_temp(tmp_path, monkeypatch):
    path = tmp_path / "new.txt"

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(files.os, "replace", fail_replace)
    result = await WriteFile().execute(
        file_path=str(path), content="lost\n",
    )

    assert not result.success
    assert not path.exists()
    assert _only_file(tmp_path) == []
