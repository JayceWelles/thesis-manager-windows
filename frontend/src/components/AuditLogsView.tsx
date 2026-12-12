import { useCallback, useEffect, useState, type FormEvent } from "react";
import { systemApi } from "../api/endpoints";
import type { AuditLogResponse } from "../types/api";
import { formatDateTimeSeconds } from "../utils/format";
import { IconRefresh, IconShield } from "./Icons";

interface AuditLogsViewProps {
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

function auditStatusClass(status: string): string {
  switch (status) {
    case "success":
      return "tm-pill tm-pill-green";
    case "denied":
    case "failure":
    case "rate_limited":
      return "tm-pill tm-pill-red";
    default:
      return "tm-pill tm-pill-amber";
  }
}

export function AuditLogsView({ onToast }: AuditLogsViewProps) {
  const [logs, setLogs] = useState<AuditLogResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [limit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [actorFilter, setActorFilter] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [appliedFilters, setAppliedFilters] = useState({ actor: "", action: "", status: "" });
  const [loading, setLoading] = useState(true);

  const loadLogs = useCallback(
    async (nextOffset: number, filters: { actor: string; action: string; status: string }) => {
      setLoading(true);
      try {
        const res = await systemApi.listAuditLogs({
          actor: filters.actor.trim() || null,
          action: filters.action.trim() || null,
          status: filters.status || null,
          limit,
          offset: nextOffset,
        });
        setLogs(res.items);
        setTotal(res.total);
      } catch (err) {
        onToast("error", err instanceof Error ? err.message : "加载审计日志失败");
      } finally {
        setLoading(false);
      }
    },
    [limit, onToast],
  );

  useEffect(() => {
    void loadLogs(offset, appliedFilters);
  }, [offset, appliedFilters, loadLogs]);

  const handleFilterSubmit = (e: FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setAppliedFilters({ actor: actorFilter, action: actionFilter, status: statusFilter });
  };

  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <div className="tm-full-view">
      <div className="tm-view-container">
        <div className="tm-view-header">
          <div>
            <h1 className="tm-view-title">安全审计日志</h1>
            <div className="tm-help">
              完整记录操作主体（含主账号与 API Token 服务身份）、来源 IP、动作与脱敏详情（共 {total} 条）
            </div>
          </div>
          <form onSubmit={handleFilterSubmit} className="tm-row-flex" style={{ flexWrap: "wrap" }}>
            <input
              className="tm-input"
              style={{ width: 150, height: 28, padding: "0 8px" }}
              value={actorFilter}
              onChange={(e) => setActorFilter(e.target.value)}
              placeholder="筛选操作主体 (actor)"
            />
            <input
              className="tm-input"
              style={{ width: 180, height: 28, padding: "0 8px" }}
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
              placeholder="精确动作如 auth.login"
            />
            <select
              className="tm-filter-select"
              value={statusFilter}
              onChange={(e) => {
                const nextStatus = e.target.value;
                setStatusFilter(nextStatus);
                setOffset(0);
                setAppliedFilters({ actor: actorFilter, action: actionFilter, status: nextStatus });
              }}
            >
              <option value="">全部结果</option>
              <option value="success">success</option>
              <option value="denied">denied</option>
              <option value="failure">failure</option>
              <option value="rate_limited">rate_limited</option>
              <option value="duplicate_detected">duplicate_detected</option>
            </select>
            <button type="submit" className="tm-btn tm-btn-primary tm-btn-sm">
              筛选
            </button>
            <button
              type="button"
              className="tm-btn tm-btn-secondary tm-btn-sm"
              onClick={() => void loadLogs(offset, appliedFilters)}
            >
              <IconRefresh size={13} />
              刷新
            </button>
          </form>
        </div>

        <div className="tm-table-wrap">
          {loading ? (
            <div className="tm-empty">正在加载审计日志…</div>
          ) : logs.length === 0 ? (
            <div className="tm-empty">
              <IconShield size={28} />
              <div>当前条件下暂无审计日志</div>
            </div>
          ) : (
            <table className="tm-table">
              <thead>
                <tr>
                  <th>ID / 时间</th>
                  <th>操作主体</th>
                  <th>来源 IP</th>
                  <th>动作</th>
                  <th>目标资源</th>
                  <th>状态</th>
                  <th>脱敏详情</th>
                </tr>
              </thead>
              <tbody>
                {logs.map((row) => (
                  <tr key={row.id}>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <div className="tm-mono">#{row.id}</div>
                      <div className="tm-help">{formatDateTimeSeconds(row.timestamp)}</div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{row.actor}</div>
                      <span className="tm-pill tm-pill-neutral">{row.actor_type}</span>
                    </td>
                    <td className="tm-mono">{row.client_ip}</td>
                    <td className="tm-mono">{row.action}</td>
                    <td>
                      {row.resource_type ? (
                        <>
                          <div>{row.resource_type}</div>
                          {row.resource_id && (
                            <div className="tm-help tm-mono">{row.resource_id.slice(0, 14)}</div>
                          )}
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <span className={auditStatusClass(row.status)}>{row.status}</span>
                    </td>
                    <td style={{ maxWidth: 280 }}>
                      {Object.keys(row.detail || {}).length > 0 ? (
                        <code className="tm-mono" style={{ wordBreak: "break-all" }}>
                          {JSON.stringify(row.detail)}
                        </code>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div className="tm-space-between">
          <span className="tm-help">
            第 {currentPage} / {totalPages} 页 · 共 {total} 条
          </span>
          <div className="tm-row-flex">
            <button
              type="button"
              className="tm-btn tm-btn-secondary tm-btn-sm"
              disabled={offset <= 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              上一页
            </button>
            <button
              type="button"
              className="tm-btn tm-btn-secondary tm-btn-sm"
              disabled={offset + limit >= total || loading}
              onClick={() => setOffset(offset + limit)}
            >
              下一页
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
