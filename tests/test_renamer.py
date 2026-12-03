"""批量重命名：规则、冲突、任务引用同步、撤销/重做与回滚。"""

from __future__ import annotations

from pathlib import Path

import pytest

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus
from audio_scribe.services.renamer import (
    MODE_ADD,
    MODE_REMOVE,
    MODE_REPLACE,
    RenameError,
    RenameRules,
    build_plan,
    execute_plan,
    redo_last,
    undo_last,
)


def make_files(folder: Path, names: list[str]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in names:
        path = folder / name
        path.write_text("x", encoding="utf-8")
        paths.append(path)
    return paths


def test_rule_add_replace_remove() -> None:
    rules = RenameRules(
        prefix_mode=MODE_REPLACE,
        prefix_old="old_",
        prefix_value="new_",
        suffix_mode=MODE_ADD,
        suffix_value="_v2",
    )
    assert rules.apply("old_lecture") == ("new_lecture_v2", [])

    remove = RenameRules(prefix_mode=MODE_REMOVE, prefix_old="2026_", suffix_mode=MODE_REMOVE,
                         suffix_old="_draft")
    assert remove.apply("2026_lecture_draft") == ("lecture", [])

    missing = RenameRules(prefix_mode=MODE_REMOVE, prefix_old="zzz_")
    stem, warnings = missing.apply("lecture")
    assert stem == "lecture"
    assert warnings


def test_build_plan_add_prefix(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3", "b.md"])
    plan = build_plan(
        Database(tmp_path / "app.db"), folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="2026_")
    )
    assert [entry.new.name for entry in plan.entries] == ["2026_a.mp3", "2026_b.md"]
    assert plan.ok


def test_conflict_blocks_plan(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3", "ba.mp3"])
    db = Database(tmp_path / "app.db")
    plan = build_plan(db, folder, [files[0]], RenameRules(prefix_mode=MODE_ADD, prefix_value="b"))
    assert not plan.ok
    assert any("已存在" in error for error in plan.errors)


def test_active_task_blocks_rename(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path=str(files[0]),
        file_name="a.mp3",
        fingerprint="f",
        file_size=1,
    )
    plan = build_plan(db, folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="p_"))
    assert not plan.ok
    assert any("不能重命名" in error for error in plan.errors)
    assert task.status is TaskStatus.PENDING


def test_completed_task_paths_are_synced_and_undo_redo(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path=str(files[0]),
        file_name="a.mp3",
        fingerprint="f",
        file_size=1,
    )
    db.update_task(task.id, status=TaskStatus.COMPLETED.value, attempts=1)
    raw_output = folder / "a_stt_raw.md"
    raw_output.write_text("x", encoding="utf-8")
    db.update_task(task.id, output_path=str(raw_output))

    plan = build_plan(db, folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="2026_"))
    assert plan.ok
    execute_plan(db, plan, undo_depth=20)
    new_path = folder / "2026_a.mp3"
    assert new_path.exists()
    updated = db.get_task(task.id)
    assert updated.source_path == str(new_path)
    assert updated.file_name == "2026_a.mp3"

    undo_last(db)
    assert files[0].exists()
    assert db.get_task(task.id).source_path == str(files[0])

    redo_last(db)
    assert new_path.exists()
    assert db.get_task(task.id).source_path == str(new_path)


def test_undo_aborts_when_file_drifted(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    plan = build_plan(db, folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="p_"))
    execute_plan(db, plan)
    new_path = folder / "p_a.mp3"
    new_path.rename(folder / "externally_moved.mp3")
    with pytest.raises(RenameError, match="不存在"):
        undo_last(db)


def test_execute_rolls_back_on_partial_failure(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3", "b.mp3"])
    db = Database(tmp_path / "app.db")
    plan = build_plan(db, folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="p_"))
    original_rename = Path.rename
    calls = {"count": 0}

    def flaky_rename(self, target):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("模拟重命名失败")
        return original_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky_rename)
    with pytest.raises(OSError, match="模拟"):
        execute_plan(db, plan)
    monkeypatch.setattr(Path, "rename", original_rename)
    assert (folder / "a.mp3").exists()
    assert (folder / "b.mp3").exists()
    assert not (folder / "p_a.mp3").exists()


def test_execute_rolls_back_when_db_sync_fails(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    plan = build_plan(db, folder, files, RenameRules(prefix_mode=MODE_ADD, prefix_value="p_"))

    def broken(*args, **kwargs):
        raise RuntimeError("db write failed")

    monkeypatch.setattr(db, "sync_paths_after_rename", broken)
    with pytest.raises(RenameError, match="已恢复全部文件"):
        execute_plan(db, plan)
    assert files[0].exists()
    assert not (folder / "p_a.mp3").exists()


def test_new_batch_clears_redo_and_prunes(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    for index in range(4):
        rules = RenameRules(prefix_mode=MODE_ADD, prefix_value=f"p{index}_")
        current = list(folder.glob("*.mp3"))
        plan = build_plan(db, folder, current, rules)
        execute_plan(db, plan, undo_depth=2)
    undo_last(db)
    assert db.latest_rename_batch("undone") is not None
    current = list(folder.glob("*.mp3"))
    plan = build_plan(db, folder, current, RenameRules(prefix_mode=MODE_ADD, prefix_value="z_"))
    execute_plan(db, plan, undo_depth=2)
    assert db.latest_rename_batch("undone") is None
    assert len(db.list_rename_batches()) <= 2


def test_suffix_before_extension_and_case_only(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    files = make_files(folder, ["a.mp3"])
    db = Database(tmp_path / "app.db")
    plan = build_plan(
        db, folder, files, RenameRules(suffix_mode=MODE_REPLACE, suffix_old="a", suffix_value="b")
    )
    assert plan.entries[0].new.name == "b.mp3"
    execute_plan(db, plan)
    assert (folder / "b.mp3").exists()
