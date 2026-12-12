import { useEffect, useState } from "react";
import { IconAlertTriangle } from "./Icons";
import { Modal } from "./Modal";

export interface ConfirmDeleteRequest {
  title: string;
  targetType: string;
  targetName: string;
  consequence?: string;
  confirmLabel?: string;
  onConfirm: () => Promise<void> | void;
}

interface ConfirmDeleteModalProps {
  request: ConfirmDeleteRequest | null;
  onClose: () => void;
}

/**
 * Mandatory confirmation dialog for every destructive operation (红线要求).
 * Always explicitly names what is being deleted and warns that the action is irreversible.
 */
export function ConfirmDeleteModal({ request, onClose }: ConfirmDeleteModalProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setBusy(false);
    setError(null);
  }, [request]);

  if (!request) return null;

  const handleConfirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await request.onConfirm();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除操作失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      size="sm"
      title={request.title}
      onClose={() => {
        if (!busy) {
          setError(null);
          onClose();
        }
      }}
      footer={
        <>
          <button
            type="button"
            className="tm-btn tm-btn-secondary"
            disabled={busy}
            onClick={() => {
              setError(null);
              onClose();
            }}
          >
            取消
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-danger"
            disabled={busy}
            onClick={handleConfirm}
          >
            {busy ? "正在执行…" : request.confirmLabel || "确认永久删除"}
          </button>
        </>
      }
    >
      <div className="tm-danger-banner">
        <IconAlertTriangle size={20} className="tm-danger-icon" />
        <div>
          <div className="tm-danger-heading">此操作不可恢复，请谨慎确认</div>
          <p className="tm-danger-text">
            即将删除{request.targetType}：
            <strong className="tm-danger-target">「{request.targetName}」</strong>
          </p>
          {request.consequence && <p className="tm-danger-sub">{request.consequence}</p>}
        </div>
      </div>
      {error && <div className="tm-alert tm-alert-error">{error}</div>}
    </Modal>
  );
}
