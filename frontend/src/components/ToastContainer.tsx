import { IconX } from "./Icons";

export interface ToastItem {
  id: number;
  kind: "success" | "error" | "info" | "warning";
  message: string;
}

interface ToastContainerProps {
  toasts: ToastItem[];
  onDismiss: (id: number) => void;
}

export function ToastContainer({ toasts, onDismiss }: ToastContainerProps) {
  if (toasts.length === 0) return null;
  return (
    <div className="tm-toast-stack" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`tm-toast tm-toast-${t.kind}`}>
          <span className="tm-toast-msg">{t.message}</span>
          <button
            type="button"
            className="tm-toast-close"
            onClick={() => onDismiss(t.id)}
            aria-label="关闭通知"
          >
            <IconX size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
