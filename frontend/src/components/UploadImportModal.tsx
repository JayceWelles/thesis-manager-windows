import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { literatureApi } from "../api/endpoints";
import type {
  AsyncTaskResponse,
  BibFormat,
  BibliographyImportResult,
  CollectionResponse,
  DuplicateConflictDetails,
  DuplicateItemResponse,
  ItemType,
  LiteratureResponse,
  TagResponse,
} from "../types/api";
import { filterValidTaxonomyIds } from "../utils/customMetadata";
import {
  BIB_FORMAT_LABELS,
  formatBytes,
  ITEM_TYPE_LABELS,
  ITEM_TYPES,
  MATCH_LEVEL_LABELS,
} from "../utils/format";
import { sanitizeCssColor } from "../utils/safety";
import type { ConfirmDeleteRequest } from "./ConfirmDeleteModal";
import { IconAlertTriangle, IconGlobe, IconImport, IconUpload } from "./Icons";
import { Modal } from "./Modal";

export type UploadModalTab = "single" | "batch" | "bib" | "snapshot";

/**
 * Supported upload file extensions aligned with backend `storage.py` magic-byte checks,
 * plus `.caj` so users on Windows can select CAJ files and see the explicit `caj2pdf` guidance.
 */
export const UPLOAD_FILE_ACCEPT =
  ".pdf,.docx,.caj,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tif,.tiff,.svg,.mp4,.webm,.mov,.mkv,.avi,.ogg";

export function isCajFilename(name: string): boolean {
  return name.trim().toLowerCase().endsWith(".caj");
}

interface UploadImportModalProps {
  open: boolean;
  initialTab: UploadModalTab;
  collections: CollectionResponse[];
  tags: TagResponse[];
  defaultCollectionId?: string | null;
  strictOfflineMode: boolean;
  onClose: () => void;
  onLiteratureAdded: (lit: LiteratureResponse) => void;
  onLibraryChanged: () => void;
  onTaskCreated: (task: AsyncTaskResponse) => void;
  onRequestDelete: (req: ConfirmDeleteRequest) => void;
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

function isAsyncTask(res: unknown): res is AsyncTaskResponse {
  return (
    typeof res === "object" &&
    res !== null &&
    "task_type" in res &&
    "progress" in res &&
    "status" in res
  );
}

export function UploadImportModal({
  open,
  initialTab,
  collections,
  tags,
  defaultCollectionId,
  strictOfflineMode,
  onClose,
  onLiteratureAdded,
  onLibraryChanged,
  onTaskCreated,
  onRequestDelete,
  onToast,
}: UploadImportModalProps) {
  const [tab, setTab] = useState<UploadModalTab>(initialTab);
  const [selectedCols, setSelectedCols] = useState<string[]>([]);
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Single upload
  const [singleFile, setSingleFile] = useState<File | null>(null);
  const [singleTitle, setSingleTitle] = useState("");
  const [singleType, setSingleType] = useState<ItemType | "">("");
  const [dupCandidates, setDupCandidates] = useState<DuplicateItemResponse[]>([]);
  const [dupTargetId, setDupTargetId] = useState<string>("");

  // Batch upload
  const [batchFiles, setBatchFiles] = useState<File[]>([]);
  const [batchOnDup, setBatchOnDup] = useState<"skip" | "keep_both">("skip");

  // Bibliography import
  const [bibMode, setBibMode] = useState<"file" | "text">("file");
  const [bibFile, setBibFile] = useState<File | null>(null);
  const [bibText, setBibText] = useState("");
  const [bibFormat, setBibFormat] = useState<BibFormat>("auto");
  const [bibOnDup, setBibOnDup] = useState<"skip" | "merge" | "keep_both">("skip");
  const [bibAsync, setBibAsync] = useState(false);
  const [bibResult, setBibResult] = useState<BibliographyImportResult | null>(null);

  // Web snapshot
  const [snapUrl, setSnapUrl] = useState("");
  const [snapTitle, setSnapTitle] = useState("");
  const [snapLocalizeImages, setSnapLocalizeImages] = useState(true);
  const [snapAsync, setSnapAsync] = useState(false);
  const [snapDupCandidates, setSnapDupCandidates] = useState<DuplicateItemResponse[]>([]);

  const validColIdSet = useMemo(() => new Set(collections.map((c) => c.id)), [collections]);
  const validTagIdSet = useMemo(() => new Set(tags.map((t) => t.id)), [tags]);
  const validIdsRef = useRef({ cols: validColIdSet, tags: validTagIdSet });

  useEffect(() => {
    validIdsRef.current = { cols: validColIdSet, tags: validTagIdSet };
  }, [validColIdSet, validTagIdSet]);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    setSelectedCols(
      defaultCollectionId
        ? filterValidTaxonomyIds([defaultCollectionId], validIdsRef.current.cols)
        : [],
    );
    setSelectedTags([]);
    setError(null);
    setSingleFile(null);
    setSingleTitle("");
    setSingleType("");
    setDupCandidates([]);
    setDupTargetId("");
    setBatchFiles([]);
    setBibFile(null);
    setBibText("");
    setBibResult(null);
    setSnapUrl("");
    setSnapTitle("");
    setSnapDupCandidates([]);
  }, [open, initialTab, defaultCollectionId]);

  useEffect(() => {
    if (!open) return;
    setSelectedCols((prev) => {
      const next = filterValidTaxonomyIds(prev, validColIdSet);
      return next.length === prev.length ? prev : next;
    });
    setSelectedTags((prev) => {
      const next = filterValidTaxonomyIds(prev, validTagIdSet);
      return next.length === prev.length ? prev : next;
    });
  }, [open, validColIdSet, validTagIdSet]);

  const toggleId = (list: string[], id: string, setter: (next: string[]) => void) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const isSingleCaj = Boolean(singleFile && isCajFilename(singleFile.name));
  const batchCajFiles = batchFiles.filter((f) => isCajFilename(f.name));

  // ==================== Single File Upload ====================

  const runSingleUpload = async (mode: "detect" | "keep_both" | "merge") => {
    if (!singleFile) {
      setError("请先选择要上传的文献文件（支持 PDF / DOCX / 图片 / 视频等）");
      return;
    }
    if (isCajFilename(singleFile.name)) {
      setError("不支持直接上传知网 .caj 文件：请先使用开源工具 caj2pdf 转换为标准 PDF 后再上传。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      let targetVersion: number | undefined;
      let targetId: string | undefined;
      if (mode === "merge") {
        targetId = dupTargetId || dupCandidates[0]?.literature_id;
        if (!targetId) {
          setError("请选择要合并的目标文献");
          setBusy(false);
          return;
        }
        const latestTarget = await literatureApi.get(targetId);
        targetVersion = latestTarget.version;
      }

      const created = await literatureApi.upload({
        file: singleFile,
        title: singleTitle,
        item_type: singleType,
        collection_ids: filterValidTaxonomyIds(selectedCols, validColIdSet),
        tag_ids: filterValidTaxonomyIds(selectedTags, validTagIdSet),
        on_duplicate: mode,
        target_literature_id: targetId,
        target_version: targetVersion,
      });
      onToast(
        "success",
        mode === "merge"
          ? `已合并元数据并关联附件到《${created.title}》`
          : `已上传并入库《${created.title}》`,
      );
      onLiteratureAdded(created);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "DUPLICATE_DETECTED") {
        const details = err.details as DuplicateConflictDetails;
        const cands = details.candidates || [];
        setDupCandidates(cands);
        setDupTargetId(cands[0]?.literature_id || "");
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "上传失败");
      }
    } finally {
      setBusy(false);
    }
  };

  /**
   * Mandatory destructive confirmation flow for `on_duplicate="replace"` (M-01 redline):
   * Fetches latest target literature + original primary filename and requires explicit
   * confirmation via ConfirmDeleteModal before permanently deleting the old primary file on disk.
   */
  const requestReplaceConfirmation = async () => {
    if (!singleFile) {
      setError("请先选择要上传的新文件");
      return;
    }
    if (isCajFilename(singleFile.name)) {
      setError("不支持直接上传知网 .caj 文件：请先使用开源工具 caj2pdf 转换为标准 PDF 后再上传。");
      return;
    }
    const targetId = dupTargetId || dupCandidates[0]?.literature_id;
    if (!targetId) {
      setError("请选择要替换主文件的目标文献");
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const latestTarget = await literatureApi.get(targetId);
      const primaryFile =
        latestTarget.files.find((f) => f.id === latestTarget.primary_file_id) ||
        latestTarget.files.find((f) => f.role === "primary") ||
        null;

      const fileToUpload = singleFile;
      const titleSnapshot = singleTitle;
      const typeSnapshot = singleType;
      const colsSnapshot = filterValidTaxonomyIds(selectedCols, validColIdSet);
      const tagsSnapshot = filterValidTaxonomyIds(selectedTags, validTagIdSet);

      onRequestDelete({
        title: "替换并永久删除原主文件",
        targetType: "文献原主文件",
        targetName: primaryFile
          ? `《${latestTarget.title}》— ${primaryFile.original_filename}`
          : `《${latestTarget.title}》的主文件`,
        consequence: primaryFile
          ? `原主文件「${primaryFile.original_filename}」（${formatBytes(primaryFile.size_bytes)}）将从本地磁盘永久删除且不可恢复，并替换为新文件「${fileToUpload.name}」（原主文件关联的 PDF 批注文件绑定也会解除）。`
          : `目标文献《${latestTarget.title}》的现有主文件（如有）将从本地磁盘永久删除且不可恢复，并替换为新文件「${fileToUpload.name}」。`,
        confirmLabel: "确认替换并永久删除",
        onConfirm: async () => {
          const updated = await literatureApi.upload({
            file: fileToUpload,
            title: titleSnapshot,
            item_type: typeSnapshot,
            collection_ids: colsSnapshot,
            tag_ids: tagsSnapshot,
            on_duplicate: "replace",
            target_literature_id: latestTarget.id,
            target_version: latestTarget.version,
          });
          onToast("success", `已永久替换主文件：《${updated.title}》`);
          onLiteratureAdded(updated);
          onClose();
        },
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取目标文献信息失败，无法执行替换");
    } finally {
      setBusy(false);
    }
  };

  const handleSingleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void runSingleUpload("detect");
  };

  // ==================== Batch Upload ====================

  const handleBatchSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (batchFiles.length === 0) {
      setError("请至少选择一个文件");
      return;
    }
    if (batchCajFiles.length > 0) {
      setError(
        `检测到 ${batchCajFiles.length} 个知网 .caj 文件：批量上传不支持 .caj，请移除或先使用 caj2pdf 转换为 PDF 后再上传。`,
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const task = await literatureApi.uploadBatch(batchFiles, batchOnDup);
      onToast("info", `已提交 ${batchFiles.length} 个文件的后台批量上传任务`);
      onTaskCreated(task);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量上传提交失败");
    } finally {
      setBusy(false);
    }
  };

  // ==================== Bibliography Import ====================

  const handleBibSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBibResult(null);

    setBusy(true);
    try {
      if (bibMode === "file") {
        if (!bibFile) {
          setError("请选择 RIS / BibTeX / EndNote / NoteExpress / CSL-JSON 题录文件");
          setBusy(false);
          return;
        }
        const res = await literatureApi.importBibliographyFile({
          file: bibFile,
          format: bibFormat,
          on_duplicate: bibOnDup,
          collection_ids: filterValidTaxonomyIds(selectedCols, validColIdSet),
          tag_ids: filterValidTaxonomyIds(selectedTags, validTagIdSet),
        });
        setBibResult(res);
        onLibraryChanged();
        onToast(
          "success",
          `题录导入完成（${res.detected_format}）：新增 ${res.imported_count}，合并 ${res.merged_count}，跳过 ${res.skipped_duplicates}`,
        );
      } else {
        if (!bibText.trim()) {
          setError("请粘贴题录文本内容");
          setBusy(false);
          return;
        }
        const res = await literatureApi.importBibliographyText({
          content: bibText,
          format: bibFormat,
          on_duplicate: bibOnDup,
          collection_ids: filterValidTaxonomyIds(selectedCols, validColIdSet),
          tag_ids: filterValidTaxonomyIds(selectedTags, validTagIdSet),
          async_mode: bibAsync,
        });
        if (isAsyncTask(res)) {
          onToast("info", "已提交题录后台异步导入任务");
          onTaskCreated(res);
          onClose();
        } else {
          setBibResult(res);
          onLibraryChanged();
          onToast(
            "success",
            `题录导入完成（${res.detected_format}）：新增 ${res.imported_count}，合并 ${res.merged_count}，跳过 ${res.skipped_duplicates}`,
          );
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "题录导入失败");
    } finally {
      setBusy(false);
    }
  };

  // ==================== Web Snapshot ====================

  const runWebSnapshot = async (onDuplicate: "detect" | "keep_both") => {
    if (!snapUrl.trim()) {
      setError("请输入以 http:// 或 https:// 开头的网页链接");
      return;
    }
    setBusy(true);
    setError(null);
    setSnapDupCandidates([]);
    try {
      const res = await literatureApi.createWebSnapshot({
        url: snapUrl.trim(),
        title: snapTitle.trim() || null,
        collection_ids: filterValidTaxonomyIds(selectedCols, validColIdSet),
        tag_ids: filterValidTaxonomyIds(selectedTags, validTagIdSet),
        localize_images: snapLocalizeImages,
        on_duplicate: onDuplicate,
        async_mode: snapAsync,
      });
      if (isAsyncTask(res)) {
        onToast("info", "已提交网页离线快照后台抓取任务");
        onTaskCreated(res);
        onClose();
      } else {
        onToast("success", `已保存网页离线快照《${res.title}》`);
        onLiteratureAdded(res);
        onClose();
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "DUPLICATE_DETECTED") {
        const details = err.details as DuplicateConflictDetails;
        setSnapDupCandidates(details.candidates || []);
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "抓取网页离线快照失败");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSnapshotSubmit = (e: FormEvent) => {
    e.preventDefault();
    void runWebSnapshot("detect");
  };

  const renderTaxonomySelectors = () =>
    (collections.length > 0 || tags.length > 0) && (
      <div className="tm-card" style={{ background: "#f8fafc" }}>
        {collections.length > 0 && (
          <div className="tm-field" style={{ marginBottom: tags.length > 0 ? 8 : 0 }}>
            <label className="tm-label">归入分类文件夹（可选）</label>
            <div className="tm-checkbox-list">
              {collections.map((c) => {
                const checked = selectedCols.includes(c.id);
                return (
                  <label key={c.id} className={`tm-check-pill ${checked ? "checked" : ""}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleId(selectedCols, c.id, setSelectedCols)}
                    />
                    {c.name}
                  </label>
                );
              })}
            </div>
          </div>
        )}
        {tags.length > 0 && (
          <div className="tm-field">
            <label className="tm-label">附加标签（可选）</label>
            <div className="tm-checkbox-list">
              {tags.map((t) => {
                const checked = selectedTags.includes(t.id);
                return (
                  <label key={t.id} className={`tm-check-pill ${checked ? "checked" : ""}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleId(selectedTags, t.id, setSelectedTags)}
                    />
                    <span
                      className="tm-tag-dot"
                      style={{ background: sanitizeCssColor(t.color) }}
                    />
                    {t.name}
                  </label>
                );
              })}
            </div>
          </div>
        )}
      </div>
    );

  return (
    <Modal
      open={open}
      size="lg"
      title="文献收集 · 上传与导入"
      subtitle="文件自动执行魔数校验、ZIP 炸弹/XXE/宏检测、EXIF 剥离与两级查重"
      onClose={() => !busy && onClose()}
    >
      <div className="tm-tab-bar" role="tablist">
        <button
          type="button"
          className={`tm-tab-btn ${tab === "single" ? "active" : ""}`}
          onClick={() => {
            setTab("single");
            setError(null);
          }}
        >
          <span className="tm-row-flex" style={{ gap: 5 }}>
            <IconUpload size={14} /> 单文件上传
          </span>
        </button>
        <button
          type="button"
          className={`tm-tab-btn ${tab === "batch" ? "active" : ""}`}
          onClick={() => {
            setTab("batch");
            setError(null);
          }}
        >
          <span className="tm-row-flex" style={{ gap: 5 }}>
            <IconUpload size={14} /> 批量上传（后台异步）
          </span>
        </button>
        <button
          type="button"
          className={`tm-tab-btn ${tab === "bib" ? "active" : ""}`}
          onClick={() => {
            setTab("bib");
            setError(null);
          }}
        >
          <span className="tm-row-flex" style={{ gap: 5 }}>
            <IconImport size={14} /> 题录导入
          </span>
        </button>
        <button
          type="button"
          className={`tm-tab-btn ${tab === "snapshot" ? "active" : ""}`}
          onClick={() => {
            setTab("snapshot");
            setError(null);
          }}
        >
          <span className="tm-row-flex" style={{ gap: 5 }}>
            <IconGlobe size={14} /> 网页离线快照
          </span>
        </button>
      </div>

      {/* Tab 1: Single Upload */}
      {tab === "single" && (
        <form
          onSubmit={handleSingleSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div className="tm-field">
            <label className="tm-label">选择文献文件 *</label>
            <input
              type="file"
              className="tm-input"
              onChange={(e) => {
                setSingleFile(e.target.files?.[0] || null);
                setDupCandidates([]);
                setError(null);
              }}
              accept={UPLOAD_FILE_ACCEPT}
            />
            {singleFile && (
              <div className="tm-help">
                已选择：{singleFile.name}（{formatBytes(singleFile.size)}）
              </div>
            )}
            {isSingleCaj && (
              <div className="tm-warning-banner" style={{ marginTop: 4 }}>
                <IconAlertTriangle size={15} style={{ flexShrink: 0 }} />
                <div>
                  检测到知网 .caj 文件：请先使用开源工具 <code>caj2pdf</code> 转换为标准 PDF
                  或在知网直接下载 PDF 版本后上传（原生 .caj 转换将在后续分片接入）。
                </div>
              </div>
            )}
          </div>

          <div className="tm-form-grid">
            <div className="tm-field">
              <label className="tm-label">自定义标题（留空则自动解析 PDF/DOCX 题名）</label>
              <input
                className="tm-input"
                value={singleTitle}
                onChange={(e) => setSingleTitle(e.target.value)}
                placeholder="自动提取"
              />
            </div>
            <div className="tm-field">
              <label className="tm-label">文献类型</label>
              <select
                className="tm-select"
                value={singleType}
                onChange={(e) => setSingleType(e.target.value as ItemType | "")}
              >
                <option value="">自动判定</option>
                {ITEM_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {ITEM_TYPE_LABELS[t]}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {renderTaxonomySelectors()}

          {dupCandidates.length > 0 && (
            <div className="tm-warning-banner" style={{ flexDirection: "column", gap: 8 }}>
              <div className="tm-row-flex" style={{ fontWeight: 600 }}>
                <IconAlertTriangle size={16} />
                两级查重命中：请选择处置方式（合并元数据 / 替换主文件 / 保留两份）
              </div>
              {dupCandidates.map((c) => (
                <label
                  key={c.literature_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    background: "#ffffff",
                    padding: "6px 10px",
                    borderRadius: 6,
                    border: "1px solid var(--warning-border)",
                    cursor: "pointer",
                  }}
                >
                  <input
                    type="radio"
                    name="dup-target"
                    checked={dupTargetId === c.literature_id}
                    onChange={() => setDupTargetId(c.literature_id)}
                  />
                  <div>
                    <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>{c.title}</div>
                    <div className="tm-help">
                      {MATCH_LEVEL_LABELS[c.match_level] || c.match_level} · 相似度{" "}
                      {Math.round(c.similarity * 100)}%
                    </div>
                  </div>
                </label>
              ))}
              <div className="tm-row-flex" style={{ flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="tm-btn tm-btn-primary tm-btn-sm"
                  disabled={busy}
                  onClick={() => void runSingleUpload("merge")}
                >
                  合并元数据并附加文件
                </button>
                <button
                  type="button"
                  className="tm-btn tm-btn-danger-outline tm-btn-sm"
                  disabled={busy || isSingleCaj}
                  onClick={() => void requestReplaceConfirmation()}
                >
                  替换目标文献主文件
                </button>
                <button
                  type="button"
                  className="tm-btn tm-btn-secondary tm-btn-sm"
                  disabled={busy}
                  onClick={() => void runSingleUpload("keep_both")}
                >
                  保留两份独立条目
                </button>
              </div>
            </div>
          )}

          {error && <div className="tm-alert tm-alert-error">{error}</div>}

          <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="tm-btn tm-btn-secondary" onClick={onClose} disabled={busy}>
              关闭
            </button>
            <button
              type="submit"
              className="tm-btn tm-btn-primary"
              disabled={busy || !singleFile || isSingleCaj}
            >
              <IconUpload size={14} />
              {busy ? "正在上传并解析…" : "开始上传"}
            </button>
          </div>
        </form>
      )}

      {/* Tab 2: Batch Upload */}
      {tab === "batch" && (
        <form
          onSubmit={handleBatchSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div className="tm-field">
            <label className="tm-label">选择多个文件（后台异步线程池解析，不阻塞界面）*</label>
            <input
              type="file"
              multiple
              className="tm-input"
              onChange={(e) => {
                setBatchFiles(Array.from(e.target.files || []));
                setError(null);
              }}
              accept={UPLOAD_FILE_ACCEPT}
            />
            {batchFiles.length > 0 && (
              <div className="tm-help">
                已选择 {batchFiles.length} 个文件，总大小{" "}
                {formatBytes(batchFiles.reduce((acc, f) => acc + f.size, 0))}
              </div>
            )}
            {batchCajFiles.length > 0 && (
              <div className="tm-warning-banner" style={{ marginTop: 4 }}>
                <IconAlertTriangle size={15} style={{ flexShrink: 0 }} />
                <div>
                  检测到 {batchCajFiles.length} 个知网 .caj 文件（
                  {batchCajFiles
                    .slice(0, 3)
                    .map((f) => f.name)
                    .join("、")}
                  {batchCajFiles.length > 3 ? " 等" : ""}
                  ）：请先使用开源工具 <code>caj2pdf</code> 转换为标准 PDF 或重新选择非 .caj 文件后上传。
                </div>
              </div>
            )}
          </div>

          <div className="tm-field">
            <label className="tm-label">遇到重复文献时</label>
            <select
              className="tm-select"
              value={batchOnDup}
              onChange={(e) => setBatchOnDup(e.target.value as "skip" | "keep_both")}
            >
              <option value="skip">跳过重复文献（推荐）</option>
              <option value="keep_both">全部保留（允许重复）</option>
            </select>
          </div>

          {error && <div className="tm-alert tm-alert-error">{error}</div>}

          <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="tm-btn tm-btn-secondary" onClick={onClose} disabled={busy}>
              关闭
            </button>
            <button
              type="submit"
              className="tm-btn tm-btn-primary"
              disabled={busy || batchFiles.length === 0 || batchCajFiles.length > 0}
            >
              <IconUpload size={14} />
              {busy ? "正在提交任务…" : `提交 ${batchFiles.length} 个文件后台导入`}
            </button>
          </div>
        </form>
      )}

      {/* Tab 3: Bibliography Import */}
      {tab === "bib" && (
        <form
          onSubmit={handleBibSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div className="tm-row-flex">
            <button
              type="button"
              className={`tm-btn tm-btn-sm ${bibMode === "file" ? "tm-btn-primary" : "tm-btn-secondary"}`}
              onClick={() => setBibMode("file")}
            >
              上传题录文件
            </button>
            <button
              type="button"
              className={`tm-btn tm-btn-sm ${bibMode === "text" ? "tm-btn-primary" : "tm-btn-secondary"}`}
              onClick={() => setBibMode("text")}
            >
              粘贴题录文本
            </button>
          </div>

          <div className="tm-form-grid">
            <div className="tm-field">
              <label className="tm-label">题录格式</label>
              <select
                className="tm-select"
                value={bibFormat}
                onChange={(e) => setBibFormat(e.target.value as BibFormat)}
              >
                {(Object.keys(BIB_FORMAT_LABELS) as BibFormat[]).map((fmt) => (
                  <option key={fmt} value={fmt}>
                    {BIB_FORMAT_LABELS[fmt]}
                  </option>
                ))}
              </select>
            </div>
            <div className="tm-field">
              <label className="tm-label">查重策略</label>
              <select
                className="tm-select"
                value={bibOnDup}
                onChange={(e) => setBibOnDup(e.target.value as "skip" | "merge" | "keep_both")}
              >
                <option value="skip">跳过已有重复条目</option>
                <option value="merge">自动合并补全已有条目元数据</option>
                <option value="keep_both">保留两份</option>
              </select>
            </div>
          </div>

          {bibMode === "file" ? (
            <div className="tm-field">
              <label className="tm-label">选择题录文件（支持知网导出 .ris / .bib / .enw / .net / .json）*</label>
              <input
                type="file"
                className="tm-input"
                accept=".ris,.bib,.enw,.net,.json,.txt"
                onChange={(e) => setBibFile(e.target.files?.[0] || null)}
              />
            </div>
          ) : (
            <>
              <div className="tm-field">
                <label className="tm-label">粘贴 RIS / BibTeX / EndNote / NoteExpress / CSL-JSON 文本 *</label>
                <textarea
                  className="tm-textarea tm-mono"
                  rows={7}
                  value={bibText}
                  onChange={(e) => setBibText(e.target.value)}
                  placeholder="例如：&#10;TY  - JOUR&#10;TI  - 优化营商环境视角下的敏捷治理研究&#10;AU  - 张三&#10;PY  - 2025&#10;ER  -"
                />
              </div>
              <label className="tm-row-flex" style={{ cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={bibAsync}
                  onChange={(e) => setBibAsync(e.target.checked)}
                />
                <span>大批量题录走后台异步任务执行</span>
              </label>
            </>
          )}

          {renderTaxonomySelectors()}

          {bibResult && (
            <div className="tm-alert tm-alert-success">
              识别格式：<strong>{bibResult.detected_format}</strong> · 解析{" "}
              <strong>{bibResult.total_parsed}</strong> 条 · 新增{" "}
              <strong>{bibResult.imported_count}</strong> 条 · 合并{" "}
              <strong>{bibResult.merged_count}</strong> 条 · 跳过重复{" "}
              <strong>{bibResult.skipped_duplicates}</strong> 条
            </div>
          )}

          {error && <div className="tm-alert tm-alert-error">{error}</div>}

          <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="tm-btn tm-btn-secondary" onClick={onClose} disabled={busy}>
              关闭
            </button>
            <button type="submit" className="tm-btn tm-btn-primary" disabled={busy}>
              <IconImport size={14} />
              {busy ? "正在导入题录…" : "导入题录"}
            </button>
          </div>
        </form>
      )}

      {/* Tab 4: Web Offline Snapshot */}
      {tab === "snapshot" && (
        <form
          onSubmit={handleSnapshotSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 12 }}
        >
          {strictOfflineMode && (
            <div className="tm-warning-banner">
              <IconAlertTriangle size={16} />
              <div>
                当前系统已启用<strong>「严格离线模式」</strong>，对外网页抓取已被安全策略禁止。
                如需抓取公开网页快照，请先在「系统设置」中关闭严格离线模式。
              </div>
            </div>
          )}

          <div className="tm-field">
            <label className="tm-label">网页链接 URL（后端强制 SSRF 防护，仅允许公网 http/https）*</label>
            <input
              className="tm-input"
              value={snapUrl}
              onChange={(e) => setSnapUrl(e.target.value)}
              placeholder="https://example.gov.cn/article/..."
              required
            />
          </div>

          <div className="tm-field">
            <label className="tm-label">自定义归档标题（留空自动抓取网页标题）</label>
            <input
              className="tm-input"
              value={snapTitle}
              onChange={(e) => setSnapTitle(e.target.value)}
              placeholder="自动提取"
            />
          </div>

          <div className="tm-row-flex" style={{ gap: 16 }}>
            <label className="tm-row-flex" style={{ cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={snapLocalizeImages}
                onChange={(e) => setSnapLocalizeImages(e.target.checked)}
              />
              <span>本地化正文图片（并剥离 EXIF）</span>
            </label>
            <label className="tm-row-flex" style={{ cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={snapAsync}
                onChange={(e) => setSnapAsync(e.target.checked)}
              />
              <span>后台异步抓取</span>
            </label>
          </div>

          {renderTaxonomySelectors()}

          {snapDupCandidates.length > 0 && (
            <div className="tm-warning-banner" style={{ flexDirection: "column", gap: 8 }}>
              <div className="tm-row-flex" style={{ fontWeight: 600 }}>
                <IconAlertTriangle size={16} />
                该链接已存在离线快照归档：
              </div>
              {snapDupCandidates.map((c) => (
                <div key={c.literature_id} className="tm-help" style={{ color: "var(--text-primary)" }}>
                  • {c.title}（抓取日：{c.accessed_date || "未知"}）
                </div>
              ))}
              <div>
                <button
                  type="button"
                  className="tm-btn tm-btn-primary tm-btn-sm"
                  disabled={busy}
                  onClick={() => void runWebSnapshot("keep_both")}
                >
                  仍要再次抓取并保留两份快照
                </button>
              </div>
            </div>
          )}

          {error && <div className="tm-alert tm-alert-error">{error}</div>}

          <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="tm-btn tm-btn-secondary" onClick={onClose} disabled={busy}>
              关闭
            </button>
            <button
              type="submit"
              className="tm-btn tm-btn-primary"
              disabled={busy || strictOfflineMode}
            >
              <IconGlobe size={14} />
              {busy ? "正在抓取快照…" : "抓取并离线归档"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
