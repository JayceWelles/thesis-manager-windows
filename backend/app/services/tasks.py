"""Local asynchronous background task queue backed by ThreadPoolExecutor + SQLite async_tasks."""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select

from app.core.database import DatabaseManager
from app.models.entities import AsyncTask

logger = logging.getLogger("thesis_manager.tasks")

ProgressCallback = Callable[[int, str], None]
TaskHandler = Callable[[str, ProgressCallback], dict[str, Any]]
CancelCallback = Callable[[], None]


class TaskManager:
    """Runs blocking/batch jobs asynchronously while persisting status/progress in SQLite."""

    def __init__(self, dbm: DatabaseManager, max_workers: int = 4) -> None:
        self.dbm = dbm
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tm-task")
        self._futures: dict[str, Future[Any]] = {}
        self._cancel_callbacks: dict[str, CancelCallback] = {}
        self._recover_interrupted_tasks()

    def _recover_interrupted_tasks(self) -> int:
        """Archive stale pending/running tasks left by a previous unclean shutdown."""
        now = datetime.now(timezone.utc)
        recovered = 0
        with self.dbm.write_session() as db:
            stale = (
                db.execute(select(AsyncTask).where(AsyncTask.status.in_(("pending", "running"))))
                .scalars()
                .all()
            )
            for row in stale:
                row.status = "failed"
                row.message = "服务重启导致未完成任务中断"
                row.error_message = "任务在上次服务异常退出或重启时中断，已自动归档为失败"
                row.finished_at = now
                recovered += 1
        if recovered:
            logger.warning("Recovered %d interrupted async task(s) on startup", recovered)
        return recovered

    def enqueue(
        self,
        *,
        task_type: str,
        created_by: str,
        payload: dict[str, Any],
        handler: TaskHandler,
        initial_message: str = "任务已提交，等待执行",
        on_cancel: CancelCallback | None = None,
    ) -> AsyncTask:
        with self.dbm.write_session() as db:
            task = AsyncTask(
                task_type=task_type,
                status="pending",
                progress=0,
                message=initial_message,
                payload_json=payload,
                created_by=created_by,
            )
            db.add(task)
            db.flush()
            task_id = task.id

        if on_cancel is not None:
            self._cancel_callbacks[task_id] = on_cancel

        def _update_progress(progress: int, message: str) -> None:
            clamped = max(0, min(100, int(progress)))
            with self.dbm.write_session() as db:
                row = db.get(AsyncTask, task_id)
                if row and row.status == "running":
                    row.progress = clamped
                    row.message = message[:500]

        def _runner() -> None:
            with self.dbm.write_session() as db:
                row = db.get(AsyncTask, task_id)
                if row is None or row.status == "cancelled":
                    cb = self._cancel_callbacks.pop(task_id, None)
                    if cb is not None:
                        cb()
                    return
                row.status = "running"
                row.started_at = datetime.now(timezone.utc)
                row.message = "正在执行任务"

            try:
                result = handler(task_id, _update_progress)
                with self.dbm.write_session() as db:
                    row = db.get(AsyncTask, task_id)
                    if row is not None and row.status != "cancelled":
                        row.status = "completed"
                        row.progress = 100
                        row.message = "任务已完成"
                        row.result_json = result
                        row.finished_at = datetime.now(timezone.utc)
            except Exception as exc:
                logger.exception("Async task %s (%s) failed", task_id, task_type)
                with self.dbm.write_session() as db:
                    row = db.get(AsyncTask, task_id)
                    if row is not None:
                        row.status = "failed"
                        row.message = "任务执行失败"
                        row.error_message = str(exc)[:2000]
                        row.finished_at = datetime.now(timezone.utc)
            finally:
                self._futures.pop(task_id, None)
                self._cancel_callbacks.pop(task_id, None)

        fut = self.executor.submit(_runner)
        self._futures[task_id] = fut

        with self.dbm.read_session() as db:
            return db.get(AsyncTask, task_id)  # type: ignore[return-value]

    def cancel(self, task_id: str) -> AsyncTask | None:
        fut = self._futures.get(task_id)
        if fut is not None:
            fut.cancel()
        cancelled_now = False
        with self.dbm.write_session() as db:
            row = db.get(AsyncTask, task_id)
            if row is None:
                return None
            if row.status == "pending":
                row.status = "cancelled"
                row.message = "任务已取消"
                row.finished_at = datetime.now(timezone.utc)
                cancelled_now = True
        if cancelled_now:
            cb = self._cancel_callbacks.pop(task_id, None)
            if cb is not None:
                cb()
        with self.dbm.read_session() as db:
            return db.get(AsyncTask, task_id)

    def shutdown(self) -> None:
        self.executor.shutdown(wait=True, cancel_futures=False)
