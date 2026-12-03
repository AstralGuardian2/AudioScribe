"""列表页共用操作：添加结果提示、重复确认、删除、重试、重新执行、打开目录。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QMessageBox, QWidget

from ..models import TaskKind, TaskRecord, TaskStatus
from ..services.task_manager import AddResult, DuplicateCandidate
from .context import AppContext
from .qt_util import confirm, open_path, show_error, show_info, show_status_message, show_warning

IN_FLIGHT = (TaskStatus.UPLOADING, TaskStatus.SUBMITTED, TaskStatus.RUNNING)


def merge_add_results(first: AddResult, second: AddResult) -> AddResult:
    return AddResult(
        added=first.added + second.added,
        skipped=first.skipped + second.skipped,
        needs_confirmation=second.needs_confirmation,
    )


def report_add_result(parent: QWidget, result: AddResult) -> None:
    if result.added:
        show_status_message(parent, f"已添加 {len(result.added)} 个任务", 6000)
    if not result.skipped:
        return
    lines = [f"• {path.name}：{reason}" for path, reason in result.skipped[:10]]
    if len(result.skipped) > 10:
        lines.append(f"…… 其余 {len(result.skipped) - 10} 个未列出")
    show_warning(
        parent,
        "部分文件未添加",
        f"成功添加 {len(result.added)} 个，跳过 {len(result.skipped)} 个：\n\n" + "\n".join(lines),
    )


def confirm_duplicates(
    parent: QWidget, candidates: list[DuplicateCandidate], kind: TaskKind
) -> list[Path]:
    """已开始过的同路径任务：逐个确认，返回用户同意继续添加的路径。"""
    confirmed: list[Path] = []
    for candidate in candidates:
        existing = candidate.existing
        output = f"\n原输出：{existing.output_path}" if existing.output_path else ""
        message = (
            f"文件 {candidate.path.name} 已有一个同路径任务：\n"
            f"状态：{existing.status.label}，创建时间：{existing.created_at}\n"
            f"执行次数：{existing.attempts}{output}\n\n"
            "已开始过的任务允许重新添加，但会创建新任务并产生新的输出文件。\n"
            "确定要继续添加吗？"
        )
        if confirm(parent, "重复任务确认", message):
            confirmed.append(candidate.path)
    return confirmed


def remove_tasks(parent: QWidget, ctx: AppContext, task_ids: list[str], kind: TaskKind) -> None:
    if not task_ids:
        show_info(parent, "删除任务", "请先选择要删除的任务。")
        return
    tasks = [task for task in (ctx.db.get_task(task_id) for task_id in task_ids) if task is not None]
    running = [task for task in tasks if task.status in IN_FLIGHT]
    if running:
        if kind is TaskKind.ASR:
            detail = (
                "正在执行的 ASR 任务会尝试调用云端取消接口；"
                "如果云端已经开始处理，任务可能继续执行并产生费用。"
            )
        else:
            detail = "正在执行的校正任务会停止本地请求和流式接收，但无法确认服务端是否立即停止生成。"
        message = (
            f"有 {len(running)} 个任务正在执行。\n\n{detail}\n\n"
            "任务记录、执行历史和已生成的部分结果都会保留，原始文件和正式输出文件不会被删除。\n\n"
            "确定要移除吗？"
        )
        if not confirm(parent, "删除正在执行的任务", message):
            return
    elif any(task.status is not TaskStatus.PENDING for task in tasks):
        if not confirm(
            parent,
            "删除任务",
            "选中的任务将被标记为「已移除」，任务记录与执行历史会保留，"
            "原始文件和已生成的正式输出文件不会被删除。\n\n确定继续吗？",
        ):
            return

    cancelling = 0
    for task_id in task_ids:
        if not ctx.manager.remove_task(task_id):  # type: ignore[union-attr]
            cancelling += 1
    if cancelling:
        show_status_message(parent, f"正在取消 {cancelling} 个任务…", 8000)
    else:
        show_status_message(parent, f"已移除 {len(task_ids)} 个任务", 6000)


def retry_failed_tasks(parent: QWidget, ctx: AppContext, task_ids: list[str]) -> None:
    failed = []
    for task_id in task_ids:
        task = ctx.db.get_task(task_id)
        if task is not None and task.status is TaskStatus.FAILED:
            failed.append(task)
    if not failed:
        show_info(parent, "重试失败任务", "请选择失败的任务。")
        return
    for task in failed:
        try:
            ctx.manager.retry_failed(task.id)  # type: ignore[union-attr]
        except (ValueError, RuntimeError) as exc:
            show_error(parent, "重试失败", str(exc))
    show_status_message(parent, f"已重新排队 {len(failed)} 个失败任务", 6000)


def rerun_tasks(parent: QWidget, ctx: AppContext, task_ids: list[str], kind: TaskKind) -> None:
    tasks = [task for task in (ctx.db.get_task(task_id) for task_id in task_ids) if task is not None]
    if not tasks:
        show_info(parent, "重新执行", "请先选择任务。")
        return
    running = [task for task in tasks if task.status in IN_FLIGHT]
    if running:
        show_warning(parent, "重新执行", "选中的任务中有正在执行的任务，请等待结束或先移除。")
        return
    if kind is TaskKind.ASR:
        detail = "重新执行会重新上传音频并提交云端转写，可能产生新的费用。"
    else:
        detail = "重新执行会重新调用模型，可能产生新的 Token 费用。"
    if not confirm(
        parent,
        "重新执行任务",
        f"将对 {len(tasks)} 个任务发起全新的请求。\n\n{detail}\n"
        "旧执行记录会保留，新结果按 (1)(2) 递增，不会覆盖旧输出。\n\n确定继续吗？",
    ):
        return
    profile = ctx.settings.active_profile()
    for task in tasks:
        try:
            if kind is TaskKind.CORRECTION:
                ctx.manager.rerun_task(  # type: ignore[union-attr]
                    task.id, model=profile.model, provider=profile.provider
                )
            else:
                ctx.manager.rerun_task(task.id)  # type: ignore[union-attr]
        except (ValueError, RuntimeError) as exc:
            show_error(parent, "重新执行失败", str(exc))
    show_status_message(parent, f"已重新排队 {len(tasks)} 个任务", 6000)


def open_source_directory(parent: QWidget, ctx: AppContext, task_id: str | None) -> None:
    task = ctx.db.get_task(task_id) if task_id else None
    if task is None:
        show_info(parent, "打开源文件目录", "请先选择一个任务。")
        return
    directory = Path(task.source_path).parent
    if not open_path(directory):
        show_warning(parent, "无法打开目录", f"目录不存在或无法打开：\n{directory}")


def open_output_directory(
    parent: QWidget, ctx: AppContext, task_id: str | None, fallback_dir: Path
) -> None:
    target: Path | None = None
    if task_id:
        task = ctx.db.get_task(task_id)
        if task is not None and task.output_path:
            target = Path(task.output_path).parent
    if target is None or not target.exists():
        fallback_dir.mkdir(parents=True, exist_ok=True)
        target = fallback_dir
    if not open_path(target):
        show_warning(parent, "无法打开目录", f"目录不存在或无法打开：\n{target}")


def selected_tasks(ctx: AppContext, task_ids: list[str]) -> list[TaskRecord]:
    return [task for task in (ctx.db.get_task(task_id) for task_id in task_ids) if task is not None]


def ask_duplicates(parent: QWidget, candidates: list[DuplicateCandidate], kind: TaskKind) -> list[Path]:
    """兼容旧调用名。"""
    return confirm_duplicates(parent, candidates, kind)


def _unused_message_box() -> None:  # pragma: no cover
    QMessageBox  # noqa: B018
