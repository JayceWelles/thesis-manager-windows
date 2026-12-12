import { useEffect, useState } from "react";
import { IconAlertTriangle } from "./Icons";
import { Modal } from "./Modal";
import type { VersionConflictDetails } from "../types/api";

export interface ConflictState {
  resourceLabel: string;
  message: string;
  details: VersionConflictDetails;
  localChanges: Record<string, unknown>;
  onReloadLatest: () => Promise<void> | void;
  onForceSaveWithLatestVersion?: (latestVersion: number) => Promise<void> | void;
}

interface ConflictModalProps {
  conflict: ConflictState | null;
  onClose: () => void;
  onError?: (message: string) => void;
}

function renderVal(v: unknown): string {
  if (v === null || v === undefined || v === "") return "（空）";
  if (Array.isArray(v)) return v.join("、") || "（空）";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/**
 * Optimistic-lock 409 VERSION_CONFLICT diff & merge dialog (BRIEF v2).
 * Never silently overwrites concurrent edits (e.g. Admin + agent).
 */
export function ConflictModal({ conflict, onClose, onError }: ConflictModalProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setBusy(false);
    setError(null);
  }, [conflict]);

  if (!conflict) return null;

  const serverState = conflict.details.current_state || {};
  const latestVersion =
    typeof conflict.details.current_version === "number"
      ? conflict.details.current_version
      : typeof serverState.version === "number"
        ? (serverState.version as number)
        : null;

  const diffKeys = Array.from(
    new Set([...Object.keys(serverState), ...Object.keys(conflict.localChanges)]),
  ).filter((k) => k !== "version");

  const handleReload = async () => {
    const current = conflict;
    setBusy(true);
    setError(null);
    try {
      await current.onReloadLatest();
      onClose();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "加载最新版本失败";
      setError(`加载最新版本失败：${msg}`);
      onError?.(msg);
    } finally {
      setBusy(false);
    }
  };

  const handleForceSave = async () => {
    if (!conflict.onForceSaveWithLatestVersion || latestVersion === null) return;
    const current = conflict;
    setBusy(true);
    setError(null);
    // Close current dialog BEFORE invoking retry so a subsequent chained 409 conflict stays visible.
    onClose();
    try {
      await current.onForceSaveWithLatestVersion!(latestVersion);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "覆盖保存失败";
      onError?.(msg);
    }
  };

  return (
    <Modal
      open
      size="lg"
      title={`并发冲突（409 Conflict）— ${conflict.resourceLabel}`}
      subtitle={conflict.message}
      onClose={() => !busy && onClose()}
      footer={
        <>
          <button
            type="button"
            className="tm-btn tm-btn-secondary"
            disabled={busy}
            onClick={onClose}
          >
            取消
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-secondary"
            disabled={busy}
            onClick={() => void handleReload()}
          >
            放弃本地改动并加载最新版本
          </button>
          {conflict.onForceSaveWithLatestVersion && latestVersion !== null && (
            <button
              type="button"
              className="tm-btn tm-btn-primary"
              disabled={busy}
              onClick={() => void handleForceSave()}
            >
              基于 v{latestVersion} 覆盖保存我的修改
            </button>
          )}
        </>
      }
    >
      <div className="tm-warning-banner">
        <IconAlertTriangle size={18} />
        <div>
          其他终端（如远程代理或另一会话）已更新此{conflict.resourceLabel}（预期版本 v
          {conflict.details.expected_version ?? "?"}，当前最新版本 v{latestVersion ?? "?"}
          {serverState.updated_by ? `，更新者：${String(serverState.updated_by)}` : ""}）。
          为防静默覆盖，请核对下方差异后再决定操作。
        </div>
      </div>

      {diffKeys.length > 0 && (
        <table className="tm-table tm-diff-table">
          <thead>
            <tr>
              <th>字段</th>
              <th>服务器最新值（v{latestVersion ?? "?"}）</th>
              <th>当前待提交修改</th>
            </tr>
          </thead>
          <tbody>
            {diffKeys.map((key) => {
              const sVal = renderVal(serverState[key]);
              const lVal =
                key in conflict.localChanges ? renderVal(conflict.localChanges[key]) : "（未修改）";
              const changed = key in conflict.localChanges && sVal !== lVal;
              return (
                <tr key={key} className={changed ? "tm-diff-changed" : ""}>
                  <td className="tm-mono">{key}</td>
                  <td>{sVal}</td>
                  <td>{lVal}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {error && <div className="tm-alert tm-alert-error">{error}</div>}
    </Modal>
  );
}
