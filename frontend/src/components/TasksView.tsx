import { useCallback, useEffect, useRef, useState } from "react";
import { tasksApi } from "../api/endpoints";
import type { AsyncTaskResponse } from "../types/api";
import {
  formatDateTimeSeconds,
  TASK_STATUS_LABELS,
  TASK_TYPE_LABELS,
} from "../utils/format";
import {
  countActiveTasks,
  isTaskActiveStatus,
  shouldPublishGlobalActiveCount,
} from "../utils/taskState";
import { IconActivity, IconRefresh, IconX } from "./Icons";

interface TasksViewProps {
  globalActiveTasksCount: number;
  onTasksSummaryChange?: (activeCount: number) => void;
  onSyncGlobalTasks?: () => void;
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

function taskStatusClass(status: string): string {
  switch (status) {
    case "completed":
      return "tm-pill tm-pill-green";
    case "running":
      return "tm-pill tm-pill-blue";
    case "pending":
      return "tm-pill tm-pill-amber";
    case "failed":
      return "tm-pill tm-pill-red";
    default:
      return "tm-pill tm-pill-neutral";
  }
}

export function TasksView({
  globalActiveTasksCount,
  onTasksSummaryChange,
  onSyncGlobalTasks,
  onToast,
}: TasksViewProps) {
  const [tasks, setTasks] = useState<AsyncTaskResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const tasksReqSeqRef = useRef(0);
  const prevGlobalActiveRef = useRef(globalActiveTasksCount);

  const loadTasks = useCallback(
    async (silent = false) => {
      const reqSeq = ++tasksReqSeqRef.current;
      if (!silent) setLoading(true);
      try {
        const res = await tasksApi.list({ status: statusFilter || null, limit: 50, offset: 0 });
        if (reqSeq !== tasksReqSeqRef.current) return;

        setTasks(res.items);
        setTotal(res.total);

        // Only unfiltered view reflects the global active task count; never let a filtered
        // subset (e.g. status="completed") clobber global badge or trigger false transitions.
        if (shouldPublishGlobalActiveCount(statusFilter)) {
          if (res.total > res.items.length) {
            onSyncGlobalTasks?.();
          } else {
            onTasksSummaryChange?.(countActiveTasks(res.items));
          }
        }
      } catch (err) {
        if (reqSeq !== tasksReqSeqRef.current) return;
        if (!silent) onToast("error", err instanceof Error ? err.message : "加载任务列表失败");
      } finally {
        if (reqSeq === tasksReqSeqRef.current && !silent) {
          setLoading(false);
        }
      }
    },
    [statusFilter, onTasksSummaryChange, onSyncGlobalTasks, onToast],
  );

  useEffect(() => {
    void loadTasks();
  }, [loadTasks]);

  // Refresh immediately when a new task is submitted while already on TasksView,
  // or when viewing a filtered tab (e.g. "completed") and global background tasks become idle
  useEffect(() => {
    const prev = prevGlobalActiveRef.current;
    prevGlobalActiveRef.current = globalActiveTasksCount;
    if (
      globalActiveTasksCount > prev ||
      (prev > 0 && globalActiveTasksCount === 0 && !shouldPublishGlobalActiveCount(statusFilter))
    ) {
      void loadTasks(true);
    }
  }, [globalActiveTasksCount, statusFilter, loadTasks]);

  const hasVisibleActive = tasks.some((t) => isTaskActiveStatus(t.status));
  const shouldPoll = hasVisibleActive || globalActiveTasksCount > 0;

  useEffect(() => {
    if (!shouldPoll) return;
    const timer = window.setInterval(() => {
      void loadTasks(true);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [shouldPoll, loadTasks]);

  const handleRefreshOne = async (taskId: string) => {
    try {
      const updated = await tasksApi.get(taskId);
      setTasks((prev) => prev.map((t) => (t.id === taskId ? updated : t)));
      onSyncGlobalTasks?.();
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "刷新任务状态失败");
    }
  };

  const handleCancel = async (task: AsyncTaskResponse) => {
    try {
      const updated = await tasksApi.cancel(task.id);
      setTasks((prev) => prev.map((t) => (t.id === task.id ? updated : t)));
      onSyncGlobalTasks?.();
      onToast("info", `已请求取消任务（当前状态：${TASK_STATUS_LABELS[updated.status] || updated.status}）`);
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "取消任务失败");
    }
  };

  return (
    <div className="tm-full-view">
      <div className="tm-view-container">
        <div className="tm-view-header">
          <div>
            <h1 className="tm-view-title">异步任务中心</h1>
            <div className="tm-help">
              批量上传、题录导入、网页快照与全库中文索引重建在本地后台线程池执行（共 {total} 条记录）
            </div>
          </div>
          <div className="tm-row-flex">
            <select
              className="tm-filter-select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="按任务状态筛选"
            >
              <option value="">全部状态</option>
              <option value="pending">排队中</option>
              <option value="running">执行中</option>
              <option value="completed">已完成</option>
              <option value="failed">失败</option>
              <option value="cancelled">已取消</option>
            </select>
            <button
              type="button"
              className="tm-btn tm-btn-secondary tm-btn-sm"
              onClick={() => {
                void loadTasks();
                onSyncGlobalTasks?.();
              }}
            >
              <IconRefresh size={14} />
              刷新
            </button>
          </div>
        </div>

        <div className="tm-table-wrap">
          {loading ? (
            <div className="tm-empty">正在加载任务记录…</div>
          ) : tasks.length === 0 ? (
            <div className="tm-empty">
              <IconActivity size={28} />
              <div>暂无异步任务记录</div>
            </div>
          ) : (
            <table className="tm-table">
              <thead>
                <tr>
                  <th>任务类型</th>
                  <th>状态</th>
                  <th>进度</th>
                  <th>说明 / 错误</th>
                  <th>发起人 / 时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => {
                  const isActive = t.status === "pending" || t.status === "running";
                  const isExpanded = expandedId === t.id;
                  return (
                    <tr key={t.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>
                          {TASK_TYPE_LABELS[t.task_type] || t.task_type}
                        </div>
                        <div className="tm-help tm-mono">{t.id.slice(0, 8)}…</div>
                      </td>
                      <td>
                        <span className={taskStatusClass(t.status)}>
                          {TASK_STATUS_LABELS[t.status] || t.status}
                        </span>
                      </td>
                      <td style={{ minWidth: 140 }}>
                        <div className="tm-progress-bar">
                          <div
                            className={`tm-progress-fill ${
                              t.status === "completed"
                                ? "completed"
                                : t.status === "failed"
                                  ? "failed"
                                  : ""
                            }`}
                            style={{ width: `${Math.max(0, Math.min(100, t.progress))}%` }}
                          />
                        </div>
                        <div className="tm-help" style={{ marginTop: 3 }}>
                          {t.progress}%
                        </div>
                      </td>
                      <td style={{ maxWidth: 340 }}>
                        <div>{t.message || "—"}</div>
                        {t.error_message && (
                          <div style={{ color: "var(--danger)", marginTop: 4 }}>
                            {t.error_message}
                          </div>
                        )}
                        {isExpanded && t.result && (
                          <pre className="tm-pre" style={{ marginTop: 6 }}>
                            {JSON.stringify(t.result, null, 2)}
                          </pre>
                        )}
                      </td>
                      <td>
                        <div>{t.created_by}</div>
                        <div className="tm-help">{formatDateTimeSeconds(t.created_at)}</div>
                        {t.finished_at && (
                          <div className="tm-help">完成：{formatDateTimeSeconds(t.finished_at)}</div>
                        )}
                      </td>
                      <td>
                        <div className="tm-row-flex" style={{ gap: 4 }}>
                          <button
                            type="button"
                            className="tm-btn tm-btn-ghost tm-btn-sm"
                            onClick={() => void handleRefreshOne(t.id)}
                            title="拉取该任务最新状态"
                          >
                            <IconRefresh size={13} />
                          </button>
                          {t.result && (
                            <button
                              type="button"
                              className="tm-btn tm-btn-secondary tm-btn-sm"
                              onClick={() => setExpandedId(isExpanded ? null : t.id)}
                            >
                              {isExpanded ? "收起结果" : "查看结果"}
                            </button>
                          )}
                          {isActive && (
                            <button
                              type="button"
                              className="tm-btn tm-btn-danger-outline tm-btn-sm"
                              onClick={() => void handleCancel(t)}
                            >
                              <IconX size={13} />
                              取消
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
