"""Tests of crash-safe writes, the startup cleanup and the vision cost reservation order."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from GameChatCollector.Operations.StartupCleaner import STALE_SECONDS, StartupCleaner
from GameChatCollector.Storage.AtomicFile import partial_path, replace_on_success
from GameChatCollector.Storage.RawStore import RawStore


def test_an_interrupted_write_leaves_the_old_target_untouched(tmp_path: Path) -> None:
    target = tmp_path / "Out" / "part-0.parquet"
    target.parent.mkdir()
    target.write_text("old")
    with pytest.raises(RuntimeError), replace_on_success(target) as temporary:
        temporary.write_text("half")
        raise RuntimeError("power cut")
    assert target.read_text() == "old"
    assert not temporary.exists()


def test_a_finished_write_replaces_the_target_and_keeps_the_extension(tmp_path: Path) -> None:
    target = tmp_path / "12.jpg"
    assert partial_path(target).name == "12.partial.jpg"
    with replace_on_success(target) as temporary:
        temporary.write_text("new")
    assert target.read_text() == "new"
    assert list(tmp_path.iterdir()) == [target]


def test_raw_store_files_are_complete_and_leave_no_partial(tmp_path: Path) -> None:
    source = tmp_path / "chat.jsonl"
    source.write_text("{}\n")
    path, _ = RawStore(tmp_path / "Raw").put_file("Chat/v1/REPLAY.jsonl", source)
    assert path.exists()
    assert not list((tmp_path / "Raw").rglob("*.partial.*"))


def test_startup_cleanup_removes_leftovers_but_keeps_data_and_fresh_scratch(tmp_path: Path) -> None:
    data, temp = tmp_path / "Data", tmp_path / "Temp"
    kept = data / "Normalized" / "Messages" / "video_id=v1" / "part-0.parquet"
    leftovers = [data / "Normalized" / "Messages" / "video_id=v1" / "part-0.partial.parquet", data / "Frames" / "v1" / "60.partial.jpg", data / "Frames" / "v1" / "60.clip.mp4"]
    for path in [kept, *leftovers]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    stale, fresh = temp / "chat_old", temp / "chat_new"
    for folder in (stale, fresh):
        folder.mkdir(parents=True)
    # a start after the files were written, so they count as leftovers
    now = time.time() + 60
    os.utime(stale, (now - STALE_SECONDS - 1, now - STALE_SECONDS - 1))
    os.utime(fresh, (now, now))
    report = StartupCleaner(data, temp, now).clean()
    assert (report.partial_files, report.clips, report.scratch_dirs) == (2, 1, 1)
    assert kept.exists() and fresh.exists() and not stale.exists()
    assert not any(path.exists() for path in leftovers)


def test_startup_cleanup_keeps_files_written_after_the_start(tmp_path: Path) -> None:
    data = tmp_path / "Data"
    cleaner = StartupCleaner(data, tmp_path / "Temp")
    running = [data / "Raw" / "chat.partial.gz", data / "Frames" / "v1" / "60.clip.mp4"]
    for path in running:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    # a downloader may backdate the modification time of a new file
    os.utime(running[1], (0, 0))
    report = cleaner.clean()
    assert (report.partial_files, report.clips) == (0, 0)
    assert all(path.exists() for path in running)


def test_startup_cleaner_also_clears_stale_folders_in_data_scratch(tmp_path: Path) -> None:
    data, temp = tmp_path / "Data", tmp_path / "Temp"
    stale = data / "Scratch" / "chat_old"
    stale.mkdir(parents=True)
    temp.mkdir()
    now = 1_000_000.0
    os.utime(stale, (now - STALE_SECONDS - 1, now - STALE_SECONDS - 1))
    assert StartupCleaner(data, temp, now).clean().scratch_dirs == 1
    assert not stale.exists()


def test_raw_keys_are_relative_so_the_data_folder_can_move(tmp_path: Path) -> None:
    source = tmp_path / "chat.jsonl"
    source.write_text("{}\n")
    old, new = RawStore(tmp_path / "C" / "Raw"), RawStore(tmp_path / "D" / "Raw")
    path, _ = old.put_file("Chat/v1/REPLAY.jsonl", source)
    key = old.to_key(path)
    assert key == "Chat/v1/REPLAY.jsonl.gz"
    assert new.resolve(key) == tmp_path / "D" / "Raw" / "Chat" / "v1" / "REPLAY.jsonl.gz"
