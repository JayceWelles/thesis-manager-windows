import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { allocateModalId, isTopModal, pushModal, removeModal } from "../utils/modalStack";
import { IconX } from "./Icons";

interface ModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  size?: "sm" | "md" | "lg" | "xl";
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}

export function Modal({
  open,
  title,
  subtitle,
  size = "md",
  onClose,
  footer,
  children,
}: ModalProps) {
  const [modalId] = useState<number>(() => allocateModalId());
  const [stackLayer, setStackLayer] = useState(1);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useLayoutEffect(() => {
    if (!open) return;
    const layer = pushModal(modalId);
    setStackLayer(layer);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (!isTopModal(modalId)) return;
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      onCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      removeModal(modalId);
    };
  }, [open, modalId]);

  if (!open) return null;

  const zIndex = 100 + Math.min(stackLayer, 90);

  return (
    <div
      className="tm-modal-backdrop"
      style={{ zIndex }}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && isTopModal(modalId)) {
          onCloseRef.current();
        }
      }}
    >
      <div className={`tm-modal tm-modal-${size}`}>
        <div className="tm-modal-header">
          <div>
            <h2 className="tm-modal-title">{title}</h2>
            {subtitle && <p className="tm-modal-subtitle">{subtitle}</p>}
          </div>
          <button
            type="button"
            className="tm-icon-btn"
            onClick={() => onCloseRef.current()}
            aria-label="关闭窗口"
            title="关闭 (Esc)"
          >
            <IconX size={18} />
          </button>
        </div>
        <div className="tm-modal-body">{children}</div>
        {footer && <div className="tm-modal-footer">{footer}</div>}
      </div>
    </div>
  );
}
