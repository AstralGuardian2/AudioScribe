"""批量重命名：前缀/后缀的新增、替换、删除，冲突校验与撤销/重做。

历史记录存放在 ``cache/app.db`` 的 rename_batches 表；清空 cache 会丢失撤销历史，
这与 cache 可删除的定位一致。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..database import Database
from ..logging_setup import get_logger
from ..models import TERMINAL_STATUSES

log = get_logger("renamer")

MODE_NONE = "none"
MODE_ADD = "add"
MODE_REPLACE = "replace"
MODE_REMOVE = "remove"
MODES = (MODE_NONE, MODE_ADD, MODE_REPLACE, MODE_REMOVE)

_ILLEGAL_CHARS = set('<>:"/\\|?*')
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
MAX_NAME_LENGTH = 255


class RenameError(Exception):
    """用户可见的重命名错误。"""


@dataclass
class RenameRules:
    prefix_mode: str = MODE_NONE
    prefix_value: str = ""
    prefix_old: str = ""
    suffix_mode: str = MODE_NONE
    suffix_value: str = ""
    suffix_old: str = ""

    def validate(self) -> None:
        for mode in (self.prefix_mode, self.suffix_mode):
            if mode not in MODES:
                raise RenameError(f"未知的重命名模式：{mode}")
        for value in (
            self.prefix_value,
            self.prefix_old,
            self.suffix_value,
            self.suffix_old,
        ):
            if any(char in _ILLEGAL_CHARS for char in value):
                raise RenameError('前缀/后缀不能包含 <>:"/\\|?* 等字符')
        if self.prefix_mode == MODE_REPLACE and not self.prefix_old:
            raise RenameError("替换前缀时必须填写“原前缀”")
        if self.suffix_mode == MODE_REPLACE and not self.suffix_old:
            raise RenameError("替换后缀时必须填写“原后缀”")
        if self.prefix_mode == MODE_REMOVE and not self.prefix_old:
            raise RenameError("删除前缀时必须填写“原前缀”")
        if self.suffix_mode == MODE_REMOVE and not self.suffix_old:
            raise RenameError("删除后缀时必须填写“原后缀”")

    def apply(self, stem: str) -> tuple[str, list[str]]:
        warnings: list[str] = []
        if self.prefix_mode == MODE_ADD:
            stem = f"{self.prefix_value}{stem}"
        elif self.prefix_mode == MODE_REPLACE:
            if self.prefix_old and stem.startswith(self.prefix_old):
                stem = f"{self.prefix_value}{stem[len(self.prefix_old):]}"
            elif self.prefix_old:
                warnings.append(f"文件名不以 {self.prefix_old!r} 开头，前缀未替换")
        elif self.prefix_mode == MODE_REMOVE:
            if self.prefix_old and stem.startswith(self.prefix_old):
                stem = stem[len(self.prefix_old):]
            elif self.prefix_old:
                warnings.append(f"文件名不以 {self.prefix_old!r} 开头，前缀未删除")

        if self.suffix_mode == MODE_ADD:
            stem = f"{stem}{self.suffix_value}"
        elif self.suffix_mode == MODE_REPLACE:
            if self.suffix_old and stem.endswith(self.suffix_old):
                stem = f"{stem[: -len(self.suffix_old)]}{self.suffix_value}"
            elif self.suffix_old:
                warnings.append(f"文件名不以 {self.suffix_old!r} 结尾，后缀未替换")
        elif self.suffix_mode == MODE_REMOVE:
            if self.suffix_old and stem.endswith(self.suffix_old):
                stem = stem[: -len(self.suffix_old)]
            elif self.suffix_old:
                warnings.append(f"文件名不以 {self.suffix_old!r} 结尾，后缀未删除")
        return stem, warnings


@dataclass
class RenameEntry:
    old: Path
    new: Path


@dataclass
class RenamePlan:
    folder: Path
    entries: list[RenameEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.entries)


@dataclass
class RenameResult:
    batch_id: str
    count: int


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _validate_new_name(new_name: str) -> str | None:
    if not new_name or new_name in (".", ".."):
        return "生成的文件名为空"
    if len(new_name) > MAX_NAME_LENGTH:
        return "文件名过长"
    if new_name[-1] in (" ", "."):
        return "文件名不能以空格或点结尾"
    stem = Path(new_name).stem
    if stem.upper() in _RESERVED_NAMES:
        return f"文件名 {stem} 是 Windows 保留名称"
    if any(char in _ILLEGAL_CHARS for char in new_name):
        return "文件名包含非法字符"
    return None


def _collect_task_paths(db: Database) -> tuple[set[str], set[str]]:
    """返回 (被活动任务引用的路径, 被任何任务/执行记录引用的路径)。"""
    active: set[str] = set()
    referenced: set[str] = set()
    tasks = db.list_tasks(include_removed=True)
    for task in tasks:
        for raw in (task.source_path, task.output_path):
            if raw:
                referenced.add(_norm(raw))
                if task.status not in TERMINAL_STATUSES:
                    active.add(_norm(raw))
    for run in db.list_all_runs():
        for raw in (run.input_path, run.output_path):
            if raw:
                referenced.add(_norm(raw))
    return active, referenced


def build_plan(
    db: Database,
    folder: Path,
    files: list[Path],
    rules: RenameRules,
) -> RenamePlan:
    rules.validate()
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise RenameError(f"文件夹不存在：{folder}")
    plan = RenamePlan(folder=folder)
    selected: list[Path] = []
    for raw in files:
        path = raw if raw.is_absolute() else folder / raw
        try:
            resolved = path.resolve()
            resolved.relative_to(folder)
        except (OSError, ValueError):
            plan.errors.append(f"{raw}：不在所选文件夹内")
            continue
        if not resolved.is_file():
            plan.errors.append(f"{path.name}：不是文件或不存在")
            continue
        selected.append(resolved)

    active_refs, _referenced_refs = _collect_task_paths(db)

    targets: dict[str, Path] = {}
    for path in selected:
        new_stem, warnings = rules.apply(path.stem)
        new_name = f"{new_stem}{path.suffix}"
        plan.warnings.extend(f"{path.name}：{warning}" for warning in warnings)
        problem = _validate_new_name(new_name)
        if problem:
            plan.errors.append(f"{path.name}：{problem}")
            continue
        new_path = path.with_name(new_name)
        if new_name == path.name:
            continue
        new_norm = _norm(new_path)
        if new_norm in targets:
            plan.errors.append(f"{path.name}：与 {targets[new_norm].name} 生成相同的新文件名")
            continue
        targets[new_norm] = path
        if new_path.exists() and new_norm != _norm(path):
            plan.errors.append(f"{path.name}：目标文件 {new_name} 已存在")
            continue
        if _norm(path) in active_refs:
            plan.errors.append(f"{path.name}：被未开始或正在执行的任务引用，不能重命名")
            continue
        plan.entries.append(RenameEntry(old=path, new=new_path))

    # 目标名与文件夹中未选中文件冲突（大小写不敏感）
    selected_norms = {_norm(path) for path in selected}
    try:
        existing = {
            _norm(child): child
            for child in folder.iterdir()
            if child.is_file() and _norm(child) not in selected_norms
        }
    except OSError as exc:
        plan.errors.append(f"读取文件夹失败：{exc}")
        existing = {}
    for entry in plan.entries:
        if _norm(entry.new) in existing:
            plan.errors.append(f"{entry.old.name}：目标文件 {entry.new.name} 已存在")
    if not plan.entries and not plan.errors and selected:
        plan.warnings.append("没有文件需要重命名（规则未改变任何文件名）")
    return plan


def _check_paths_free(paths: list[Path], *, ignore: set[str]) -> None:
    for path in paths:
        norm = _norm(path)
        if norm in ignore:
            continue
        if path.exists():
            raise RenameError(f"路径已被占用：{path.name}")


def _perform(entries: list[RenameEntry], *, reverse: bool = False) -> None:
    """按顺序重命名；失败时把已完成的部分改回。"""
    done: list[tuple[Path, Path]] = []
    try:
        for entry in entries:
            source, target = (entry.new, entry.old) if reverse else (entry.old, entry.new)
            if _norm(source) == _norm(target):
                # 仅大小写变化：Windows 上需要经过临时名，失败时要改回原名
                temporary = source.with_name(source.name + ".rename_tmp")
                source.rename(temporary)
                try:
                    temporary.rename(target)
                except OSError:
                    temporary.rename(source)
                    raise
                done.append((source, target))
                continue
            if target.exists():
                raise RenameError(f"目标文件已存在：{target.name}")
            source.rename(target)
            done.append((source, target))
    except Exception:
        for source, target in reversed(done):
            try:
                target.rename(source)
            except OSError:
                log.exception("回滚重命名失败：%s -> %s", target, source)
        raise


def execute_plan(db: Database, plan: RenamePlan, *, undo_depth: int = 20) -> RenameResult:
    if not plan.entries:
        raise RenameError("没有可执行的重命名")
    _check_paths_free(
        [entry.new for entry in plan.entries],
        ignore={_norm(entry.old) for entry in plan.entries},
    )
    mapping = {str(entry.old): str(entry.new) for entry in plan.entries}
    _perform(plan.entries)
    try:
        db.sync_paths_after_rename(mapping)
    except Exception as exc:
        log.exception("同步任务路径失败，回滚文件重命名")
        _perform(plan.entries, reverse=True)
        raise RenameError(f"更新任务路径失败，已恢复全部文件：{exc}") from exc
    entries_json = json.dumps(
        [{"old": str(entry.old), "new": str(entry.new)} for entry in plan.entries],
        ensure_ascii=False,
    )
    batch_id = db.add_rename_batch(label=plan.folder.name, entries_json=entries_json)
    db.prune_rename_batches(undo_depth)
    log.info("批量重命名完成：%s 个文件，批次 %s", len(plan.entries), batch_id)
    return RenameResult(batch_id=batch_id, count=len(plan.entries))


def _load_entries(raw: str) -> list[RenameEntry]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RenameError("重命名历史记录损坏") from exc
    entries: list[RenameEntry] = []
    for item in data:
        entries.append(RenameEntry(old=Path(item["old"]), new=Path(item["new"])))
    return entries


def undo_last(db: Database) -> RenameResult:
    batch = db.latest_rename_batch("active")
    if batch is None:
        raise RenameError("没有可以撤销的重命名")
    entries = _load_entries(batch["entries_json"])
    for entry in entries:
        if not entry.new.exists():
            raise RenameError(f"撤销失败：文件已不存在 {entry.new.name}")
        if entry.old.exists() and _norm(entry.old) != _norm(entry.new):
            raise RenameError(f"撤销失败：原文件名已被占用 {entry.old.name}")
    _perform(entries, reverse=True)
    try:
        db.sync_paths_after_rename({str(entry.new): str(entry.old) for entry in entries})
    except Exception as exc:
        _perform(entries)
        raise RenameError(f"恢复任务路径失败，文件已恢复原状：{exc}") from exc
    db.set_rename_batch_state(batch["id"], "undone")
    return RenameResult(batch_id=batch["id"], count=len(entries))


def redo_last(db: Database) -> RenameResult:
    batch = db.latest_rename_batch("undone")
    if batch is None:
        raise RenameError("没有可以重做的重命名")
    entries = _load_entries(batch["entries_json"])
    for entry in entries:
        if not entry.old.exists():
            raise RenameError(f"重做失败：文件已不存在 {entry.old.name}")
        if entry.new.exists() and _norm(entry.new) != _norm(entry.old):
            raise RenameError(f"重做失败：目标文件名已被占用 {entry.new.name}")
    _perform(entries)
    try:
        db.sync_paths_after_rename({str(entry.old): str(entry.new) for entry in entries})
    except Exception as exc:
        _perform(entries, reverse=True)
        raise RenameError(f"更新任务路径失败，文件已恢复原状：{exc}") from exc
    db.set_rename_batch_state(batch["id"], "active")
    return RenameResult(batch_id=batch["id"], count=len(entries))
