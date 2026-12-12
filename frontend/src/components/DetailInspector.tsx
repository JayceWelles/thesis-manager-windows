import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { annotationsApi, literatureApi, notesApi } from "../api/endpoints";
import type {
  AnnotationResponse,
  CollectionResponse,
  LiteratureResponse,
  NoteResponse,
  NoteType,
  ReadingStatus,
  TagResponse,
  VersionConflictDetails,
  WebSnapshotDetailResponse,
} from "../types/api";
import {
  ANNOTATION_COLORS,
  CUSTOM_METADATA_TEMPLATES,
  formatBytes,
  formatDateTime,
  ITEM_TYPE_LABELS,
  NOTE_TYPE_LABELS,
  READING_STATUS_LABELS,
  READING_STATUSES,
} from "../utils/format";
import { annotationColorToBg, isSafeHttpUrl, sanitizeCssColor } from "../utils/safety";
import type { ConfirmDeleteRequest } from "./ConfirmDeleteModal";
import type { ConflictState } from "./ConflictModal";
import {
  IconBook,
  IconDownload,
  IconEdit,
  IconFileText,
  IconGlobe,
  IconHighlighter,
  IconNote,
  IconPlus,
  IconStar,
  IconTrash,
} from "./Icons";

interface DetailInspectorProps {
  literature: LiteratureResponse | null;
  loading: boolean;
  collections: CollectionResponse[];
  tags: TagResponse[];
  onEditLiterature: (lit: LiteratureResponse) => void;
  onLiteratureUpdated: (lit: LiteratureResponse) => void;
  onLiteratureDeleted: (id: string) => void;
  onRequestDelete: (req: ConfirmDeleteRequest) => void;
  onConflict: (c: ConflictState) => void;
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

type DetailTab = "overview" | "files" | "notes" | "annotations";

const SAFE_INLINE_IMAGE_MIMES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/gif",
]);

export function DetailInspector({
  literature,
  loading,
  collections,
  tags,
  onEditLiterature,
  onLiteratureUpdated,
  onLiteratureDeleted,
  onRequestDelete,
  onConflict,
  onToast,
}: DetailInspectorProps) {
  const [tab, setTab] = useState<DetailTab>("overview");
  const [showCsl, setShowCsl] = useState(false);

  // Notes state
  const [notes, setNotes] = useState<NoteResponse[]>([]);
  const [notesLoading, setNotesLoading] = useState(false);
  const [noteFormOpen, setNoteFormOpen] = useState(false);
  const [editingNote, setEditingNote] = useState<NoteResponse | null>(null);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteType, setNoteType] = useState<NoteType>("general");
  const [noteContent, setNoteContent] = useState("");
  const [noteBusy, setNoteBusy] = useState(false);

  // Annotations state
  const [annotations, setAnnotations] = useState<AnnotationResponse[]>([]);
  const [annsLoading, setAnnsLoading] = useState(false);
  const [annFormOpen, setAnnFormOpen] = useState(false);
  const [editingAnn, setEditingAnn] = useState<AnnotationResponse | null>(null);
  const [annPage, setAnnPage] = useState("1");
  const [annColor, setAnnColor] = useState("yellow");
  const [annQuote, setAnnQuote] = useState("");
  const [annComment, setAnnComment] = useState("");
  const [annFileId, setAnnFileId] = useState("");
  const [annBusy, setAnnBusy] = useState(false);

  // Snapshot state
  const [snapshot, setSnapshot] = useState<WebSnapshotDetailResponse | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [snapshotView, setSnapshotView] = useState<"html" | "markdown">("html");

  const notesSeqRef = useRef(0);
  const annsSeqRef = useRef(0);
  const snapSeqRef = useRef(0);

  const litId = literature?.id ?? null;

  const loadNotes = useCallback(
    async (id: string) => {
      const seq = ++notesSeqRef.current;
      setNotesLoading(true);
      try {
        const list = await notesApi.list(id);
        if (seq !== notesSeqRef.current) return;
        setNotes(list);
      } catch (err) {
        if (seq !== notesSeqRef.current) return;
        onToast("error", err instanceof Error ? err.message : "加载笔记失败");
      } finally {
        if (seq === notesSeqRef.current) setNotesLoading(false);
      }
    },
    [onToast],
  );

  const loadAnnotations = useCallback(
    async (id: string) => {
      const seq = ++annsSeqRef.current;
      setAnnsLoading(true);
      try {
        const list = await annotationsApi.list(id);
        if (seq !== annsSeqRef.current) return;
        setAnnotations(list);
      } catch (err) {
        if (seq !== annsSeqRef.current) return;
        onToast("error", err instanceof Error ? err.message : "加载 PDF 批注失败");
      } finally {
        if (seq === annsSeqRef.current) setAnnsLoading(false);
      }
    },
    [onToast],
  );

  const loadSnapshot = useCallback(async (id: string) => {
    const seq = ++snapSeqRef.current;
    setSnapshotLoading(true);
    try {
      const snap = await literatureApi.getSnapshot(id);
      if (seq !== snapSeqRef.current) return;
      setSnapshot(snap);
    } catch {
      if (seq !== snapSeqRef.current) return;
      setSnapshot(null);
    } finally {
      if (seq === snapSeqRef.current) setSnapshotLoading(false);
    }
  }, []);

  useEffect(() => {
    setNoteFormOpen(false);
    setEditingNote(null);
    setAnnFormOpen(false);
    setEditingAnn(null);
    setSnapshot(null);
    setShowCsl(false);

    if (!litId) {
      setNotes([]);
      setAnnotations([]);
      return;
    }
    void loadNotes(litId);
    void loadAnnotations(litId);
    if (literature?.snapshot_html_file_id || literature?.snapshot_fetched_at) {
      void loadSnapshot(litId);
    }
  }, [litId, literature?.snapshot_html_file_id, literature?.snapshot_fetched_at, loadNotes, loadAnnotations, loadSnapshot]);

  const quickPatchLiterature = async (
    patch: { reading_status?: ReadingStatus; importance?: number; collection_ids?: string[]; tag_ids?: string[] },
    overrideVersion?: number,
  ) => {
    if (!literature) return;
    try {
      const updated = await literatureApi.update(literature.id, {
        version: overrideVersion ?? literature.version,
        ...patch,
      });
      onLiteratureUpdated(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "VERSION_CONFLICT") {
        onConflict({
          resourceLabel: `文献《${literature.title}》`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: patch,
          onReloadLatest: async () => {
            try {
              const latest = await literatureApi.get(literature.id);
              onLiteratureUpdated(latest);
            } catch (reloadErr) {
              if (reloadErr instanceof ApiError && reloadErr.status === 404) {
                onLiteratureDeleted(literature.id);
              }
              throw reloadErr;
            }
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await quickPatchLiterature(patch, latestV);
          },
        });
      } else {
        onToast("error", err instanceof Error ? err.message : "更新文献状态失败");
      }
    }
  };

  // ==================== Note CRUD ====================

  const openNewNote = () => {
    setEditingNote(null);
    setNoteTitle("");
    setNoteType("general");
    setNoteContent("");
    setNoteFormOpen(true);
  };

  const openEditNote = (n: NoteResponse) => {
    setEditingNote(n);
    setNoteTitle(n.title);
    setNoteType(n.note_type);
    setNoteContent(n.content);
    setNoteFormOpen(true);
  };

  const saveNote = async (overrideVersion?: number) => {
    if (!literature) return;
    if (!noteContent.trim()) {
      onToast("warning", "笔记内容不能为空");
      return;
    }
    setNoteBusy(true);
    try {
      if (editingNote) {
        await notesApi.update(editingNote.id, {
          version: overrideVersion ?? editingNote.version,
          title: noteTitle.trim(),
          note_type: noteType,
          content: noteContent,
        });
        onToast("success", "已保存笔记修改");
      } else {
        await notesApi.create(literature.id, {
          title: noteTitle.trim(),
          note_type: noteType,
          content: noteContent,
        });
        onToast("success", "已添加文献笔记（已同步中文全文索引）");
      }
      setNoteFormOpen(false);
      setEditingNote(null);
      await loadNotes(literature.id);
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        err.code === "VERSION_CONFLICT" &&
        editingNote
      ) {
        onConflict({
          resourceLabel: `文献笔记「${editingNote.title || "无标题"}」`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: { title: noteTitle.trim(), content: noteContent },
          onReloadLatest: async () => {
            await loadNotes(literature.id);
            setNoteFormOpen(false);
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await saveNote(latestV);
          },
        });
      } else {
        onToast("error", err instanceof Error ? err.message : "保存笔记失败");
      }
    } finally {
      setNoteBusy(false);
    }
  };

  const handleNoteSubmit = (e: FormEvent) => {
    e.preventDefault();
    void saveNote();
  };

  // ==================== Annotation CRUD ====================

  const openNewAnn = () => {
    setEditingAnn(null);
    setAnnPage("1");
    setAnnColor("yellow");
    setAnnQuote("");
    setAnnComment("");
    setAnnFileId(literature?.primary_file_id || "");
    setAnnFormOpen(true);
  };

  const openEditAnn = (a: AnnotationResponse) => {
    setEditingAnn(a);
    setAnnPage(String(a.page_number));
    setAnnColor(a.color || "yellow");
    setAnnQuote(a.quoted_text);
    setAnnComment(a.comment);
    setAnnFileId(a.file_asset_id || "");
    setAnnFormOpen(true);
  };

  const saveAnnotation = async (overrideVersion?: number) => {
    if (!literature) return;
    const pageNum = Number.parseInt(annPage, 10);
    if (!editingAnn && (Number.isNaN(pageNum) || pageNum < 1)) {
      onToast("warning", "页码必须为大于等于 1 的整数");
      return;
    }
    if (!annQuote.trim() && !annComment.trim()) {
      onToast("warning", "请至少填写摘录文本或批注内容");
      return;
    }
    setAnnBusy(true);
    try {
      if (editingAnn) {
        await annotationsApi.update(editingAnn.id, {
          version: overrideVersion ?? editingAnn.version,
          quoted_text: annQuote,
          comment: annComment,
          color: annColor,
        });
        onToast("success", "已更新 PDF 批注");
      } else {
        await annotationsApi.create(literature.id, {
          file_asset_id: annFileId || null,
          page_number: pageNum,
          rects: [{ x: 0.1, y: 0.1, width: 0.8, height: 0.05 }],
          quoted_text: annQuote,
          comment: annComment,
          color: annColor,
        });
        onToast("success", "已添加结构化 PDF 批注");
      }
      setAnnFormOpen(false);
      setEditingAnn(null);
      await loadAnnotations(literature.id);
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        err.code === "VERSION_CONFLICT" &&
        editingAnn
      ) {
        onConflict({
          resourceLabel: `第 ${editingAnn.page_number} 页 PDF 批注`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: { quoted_text: annQuote, comment: annComment, color: annColor },
          onReloadLatest: async () => {
            await loadAnnotations(literature.id);
            setAnnFormOpen(false);
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await saveAnnotation(latestV);
          },
        });
      } else {
        onToast("error", err instanceof Error ? err.message : "保存批注失败");
      }
    } finally {
      setAnnBusy(false);
    }
  };

  const handleAnnSubmit = (e: FormEvent) => {
    e.preventDefault();
    void saveAnnotation();
  };

  if (loading && !literature) {
    return (
      <aside className="tm-detail-pane">
        <div className="tm-empty">正在加载文献详情…</div>
      </aside>
    );
  }

  if (!literature) {
    return (
      <aside className="tm-detail-pane" aria-label="文献详情检查器">
        <div className="tm-empty" style={{ marginTop: 48 }}>
          <IconBook size={36} />
          <div style={{ fontWeight: 600, color: "var(--text-secondary)" }}>未选择文献</div>
          <div className="tm-help" style={{ maxWidth: 280 }}>
            点击左侧列表中的任意文献条目，查看元数据、下载附件、预览网页离线快照、管理文献笔记与 PDF 批注。
          </div>
        </div>
      </aside>
    );
  }

  const colMap = new Map(collections.map((c) => [c.id, c]));
  const tagMap = new Map(tags.map((t) => [t.id, t]));
  const visibleCollections = literature.collection_ids
    .map((cid) => colMap.get(cid))
    .filter((c): c is CollectionResponse => Boolean(c));
  const visibleTags = literature.tag_ids
    .map((tid) => tagMap.get(tid))
    .filter((t): t is TagResponse => Boolean(t));
  const customEntries = Object.entries(literature.custom_metadata || {});
  const customLabelMap = new Map(
    (CUSTOM_METADATA_TEMPLATES[literature.item_type] || []).map((f) => [f.key, f.label]),
  );

  return (
    <aside className="tm-detail-pane" aria-label="文献详情检查器">
      {/* Header */}
      <div className="tm-detail-header">
        <div className="tm-space-between">
          <div className="tm-row-flex" style={{ gap: 6 }}>
            <span className="tm-pill tm-pill-blue">
              {ITEM_TYPE_LABELS[literature.item_type] || literature.item_type}
            </span>
            <span className="tm-pill tm-pill-neutral tm-mono">v{literature.version}</span>
          </div>
          <div className="tm-row-flex" style={{ gap: 6 }}>
            <button
              type="button"
              className="tm-btn tm-btn-secondary tm-btn-sm"
              onClick={() => onEditLiterature(literature)}
            >
              <IconEdit size={13} />
              编辑
            </button>
            <button
              type="button"
              className="tm-btn tm-btn-danger-outline tm-btn-sm"
              onClick={() =>
                onRequestDelete({
                  title: "永久删除文献",
                  targetType: "文献条目",
                  targetName: literature.title,
                  consequence: `将同时永久删除该文献关联的 ${literature.files.length} 个文件记录（无其他引用的本地附件文件也会被清理）、全部文献笔记与 PDF 批注，并从全文索引移除。`,
                  onConfirm: async () => {
                    await literatureApi.delete(literature.id, literature.version);
                    onLiteratureDeleted(literature.id);
                    onToast("success", `已永久删除文献《${literature.title}》`);
                  },
                })
              }
            >
              <IconTrash size={13} />
              删除
            </button>
          </div>
        </div>

        <h2 className="tm-detail-title tm-selectable">{literature.title}</h2>

        <div className="tm-detail-controls">
          <div className="tm-row-flex" style={{ gap: 6 }}>
            <span className="tm-help">阅读状态</span>
            <select
              className="tm-filter-select"
              value={literature.reading_status}
              onChange={(e) =>
                void quickPatchLiterature({
                  reading_status: e.target.value as ReadingStatus,
                })
              }
              aria-label="修改阅读状态"
            >
              {READING_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {READING_STATUS_LABELS[s]}
                </option>
              ))}
            </select>
          </div>

          <div className="tm-stars" role="group" aria-label="重要度星级">
            {[1, 2, 3, 4, 5].map((star) => (
              <button
                key={star}
                type="button"
                className={`tm-star-btn ${star <= literature.importance ? "active" : ""}`}
                title={
                  star === literature.importance ? "点击清除星级" : `设为 ${star} 星重要度`
                }
                onClick={() =>
                  void quickPatchLiterature({
                    importance: star === literature.importance ? 0 : star,
                  })
                }
              >
                <IconStar size={15} filled={star <= literature.importance} />
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Sub-Tabs */}
      <div className="tm-detail-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "overview"}
          className={`tm-detail-tab ${tab === "overview" ? "active" : ""}`}
          onClick={() => setTab("overview")}
        >
          元数据
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "files"}
          className={`tm-detail-tab ${tab === "files" ? "active" : ""}`}
          onClick={() => setTab("files")}
        >
          附件与快照 ({literature.files.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "notes"}
          className={`tm-detail-tab ${tab === "notes" ? "active" : ""}`}
          onClick={() => setTab("notes")}
        >
          笔记 ({notes.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "annotations"}
          className={`tm-detail-tab ${tab === "annotations" ? "active" : ""}`}
          onClick={() => setTab("annotations")}
        >
          PDF 批注 ({annotations.length})
        </button>
      </div>

      {/* Tab Contents */}
      <div className="tm-detail-scroll">
        {tab === "overview" && (
          <>
            <div className="tm-card">
              <div className="tm-kv-grid">
                <div className="tm-kv-label">作者</div>
                <div className="tm-kv-value">
                  {literature.authors.length > 0 ? literature.authors.join("；") : "—"}
                </div>

                <div className="tm-kv-label">出版年份</div>
                <div className="tm-kv-value">{literature.year ?? "—"}</div>

                <div className="tm-kv-label">期刊/出处</div>
                <div className="tm-kv-value">{literature.journal_or_venue || "—"}</div>

                {(literature.volume || literature.issue || literature.pages) && (
                  <>
                    <div className="tm-kv-label">卷/期/页</div>
                    <div className="tm-kv-value">
                      {[
                        literature.volume && `第 ${literature.volume} 卷`,
                        literature.issue && `第 ${literature.issue} 期`,
                        literature.pages && `pp. ${literature.pages}`,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                  </>
                )}

                {literature.publisher && (
                  <>
                    <div className="tm-kv-label">出版单位</div>
                    <div className="tm-kv-value">{literature.publisher}</div>
                  </>
                )}

                {literature.doi && (
                  <>
                    <div className="tm-kv-label">DOI</div>
                    <div className="tm-kv-value tm-mono">{literature.doi}</div>
                  </>
                )}

                {literature.isbn && (
                  <>
                    <div className="tm-kv-label">ISBN</div>
                    <div className="tm-kv-value tm-mono">{literature.isbn}</div>
                  </>
                )}

                {literature.url && (
                  <>
                    <div className="tm-kv-label">来源链接</div>
                    <div className="tm-kv-value">
                      {isSafeHttpUrl(literature.url) ? (
                        <a href={literature.url} target="_blank" rel="noopener noreferrer">
                          {literature.url}
                        </a>
                      ) : (
                        <span className="tm-mono">{literature.url}</span>
                      )}
                    </div>
                  </>
                )}

                {literature.accessed_date && (
                  <>
                    <div className="tm-kv-label">抓取/访问日</div>
                    <div className="tm-kv-value">{literature.accessed_date}</div>
                  </>
                )}

                <div className="tm-kv-label">语言/索引</div>
                <div className="tm-kv-value">
                  {literature.language || "zh"} ·{" "}
                  {literature.has_full_text ? "已提取全文入库" : "仅元数据入库"}
                </div>
              </div>
            </div>

            {literature.keywords.length > 0 && (
              <div className="tm-card">
                <div className="tm-card-title">关键词</div>
                <div className="tm-checkbox-list">
                  {literature.keywords.map((kw, i) => (
                    <span key={`${kw}-${i}`} className="tm-pill tm-pill-neutral">
                      {kw}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {literature.abstract && (
              <div className="tm-card">
                <div className="tm-card-title">摘要</div>
                <div style={{ whiteSpace: "pre-wrap", color: "var(--text-secondary)" }}>
                  {literature.abstract}
                </div>
              </div>
            )}

            {customEntries.length > 0 && (
              <div className="tm-card">
                <div className="tm-card-title">专属扩展元数据</div>
                <div className="tm-kv-grid">
                  {customEntries.map(([k, v]) => (
                    <div key={k} style={{ display: "contents" }}>
                      <div className="tm-kv-label">{customLabelMap.get(k) || k}</div>
                      <div className="tm-kv-value">
                        {typeof v === "string" ? v : JSON.stringify(v)}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Collections & Tags Quick Assignment */}
            <div className="tm-card">
              <div className="tm-card-title">所属分类与标签</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div>
                  <div className="tm-help" style={{ marginBottom: 4 }}>
                    分类文件夹
                  </div>
                  <div className="tm-checkbox-list">
                    {visibleCollections.length === 0 ? (
                      <span className="tm-help">未归类（点击上方「编辑」分配分类）</span>
                    ) : (
                      visibleCollections.map((col) => (
                        <span key={col.id} className="tm-pill tm-pill-blue">
                          {col.name}
                        </span>
                      ))
                    )}
                  </div>
                </div>
                <div>
                  <div className="tm-help" style={{ marginBottom: 4 }}>
                    标签
                  </div>
                  <div className="tm-checkbox-list">
                    {visibleTags.length === 0 ? (
                      <span className="tm-help">暂无标签</span>
                    ) : (
                      visibleTags.map((t) => (
                        <span key={t.id} className="tm-pill tm-pill-neutral">
                          <span
                            className="tm-tag-dot"
                            style={{
                              width: 7,
                              height: 7,
                              background: sanitizeCssColor(t.color),
                            }}
                          />
                          {t.name}
                        </span>
                      ))
                    )}
                  </div>
                </div>
              </div>
            </div>

            {/* CSL-JSON Preview + Audit Footer */}
            <div className="tm-card">
              <div className="tm-card-title">
                <span>CSL-JSON 题录数据</span>
                <button
                  type="button"
                  className="tm-btn tm-btn-ghost tm-btn-sm"
                  onClick={() => setShowCsl((v) => !v)}
                >
                  {showCsl ? "收起" : "展开查看"}
                </button>
              </div>
              {showCsl && (
                <pre className="tm-pre">{JSON.stringify(literature.csl_json, null, 2)}</pre>
              )}
              <div className="tm-help" style={{ marginTop: 6 }}>
                创建：{literature.created_by}（{formatDateTime(literature.created_at)}） · 更新：
                {literature.updated_by}（{formatDateTime(literature.updated_at)}）
              </div>
            </div>
          </>
        )}

        {tab === "files" && (
          <>
            <div className="tm-card">
              <div className="tm-card-title">
                <span>本地文件资产 ({literature.files.length})</span>
              </div>
              {literature.files.length === 0 ? (
                <div className="tm-help">暂无关联文件附件。</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {literature.files.map((f) => {
                    const url = literatureApi.fileUrl(literature.id, f.id);
                    const isSafeImg = SAFE_INLINE_IMAGE_MIMES.has(f.mime_type);
                    const isDownloadOnly =
                      f.mime_type === "image/svg+xml" || f.mime_type === "text/html";
                    return (
                      <div
                        key={f.id}
                        style={{
                          padding: "8px 10px",
                          border: "1px solid var(--border-subtle)",
                          borderRadius: 6,
                          background: "#fafbfd",
                        }}
                      >
                        <div className="tm-space-between">
                          <div className="tm-row-flex" style={{ minWidth: 0 }}>
                            <IconFileText size={15} style={{ flexShrink: 0 }} />
                            <strong
                              style={{
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                                whiteSpace: "nowrap",
                              }}
                              title={f.original_filename}
                            >
                              {f.original_filename}
                            </strong>
                          </div>
                          <a
                            href={url}
                            target={isDownloadOnly ? undefined : "_blank"}
                            rel="noopener noreferrer"
                            download={isDownloadOnly ? f.original_filename : undefined}
                            className="tm-btn tm-btn-secondary tm-btn-sm"
                          >
                            <IconDownload size={13} />
                            {isDownloadOnly ? "安全下载" : "打开/下载"}
                          </a>
                        </div>
                        <div className="tm-lit-meta" style={{ marginTop: 5 }}>
                          <span className="tm-pill tm-pill-neutral">{f.role}</span>
                          <span>{f.detected_kind.toUpperCase()}</span>
                          <span>{formatBytes(f.size_bytes)}</span>
                          {f.page_count != null && <span>{f.page_count} 页</span>}
                          {f.width && f.height && (
                            <span>
                              {f.width}×{f.height}
                              {f.dpi ? ` (${f.dpi} DPI)` : ""}
                            </span>
                          )}
                          {f.exif_stripped && (
                            <span className="tm-pill tm-pill-green">EXIF 已剥离</span>
                          )}
                        </div>
                        <div className="tm-help tm-mono" style={{ marginTop: 3 }}>
                          SHA-256: {f.sha256.slice(0, 16)}…
                        </div>
                        {isDownloadOnly && (
                          <div className="tm-help" style={{ marginTop: 3, color: "var(--warning)" }}>
                            安全策略：SVG / HTML 附件禁止同源内联渲染，仅支持下载查看。
                          </div>
                        )}
                        {isSafeImg && (
                          <div style={{ marginTop: 8 }}>
                            <img
                              src={url}
                              alt={f.original_filename}
                              style={{
                                maxWidth: "100%",
                                maxHeight: 200,
                                borderRadius: 4,
                                border: "1px solid var(--border-subtle)",
                              }}
                            />
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Web Offline Snapshot Viewer */}
            {(literature.snapshot_html_file_id || snapshot || snapshotLoading) && (
              <div className="tm-card">
                <div className="tm-card-title">
                  <span className="tm-row-flex">
                    <IconGlobe size={14} />
                    网页离线快照
                  </span>
                  <div className="tm-row-flex">
                    <button
                      type="button"
                      className={`tm-btn tm-btn-sm ${
                        snapshotView === "html" ? "tm-btn-primary" : "tm-btn-secondary"
                      }`}
                      onClick={() => setSnapshotView("html")}
                    >
                      沙箱 HTML 预览
                    </button>
                    <button
                      type="button"
                      className={`tm-btn tm-btn-sm ${
                        snapshotView === "markdown" ? "tm-btn-primary" : "tm-btn-secondary"
                      }`}
                      onClick={() => setSnapshotView("markdown")}
                    >
                      Markdown 正文
                    </button>
                  </div>
                </div>
                {snapshotLoading ? (
                  <div className="tm-help">正在加载离线快照…</div>
                ) : snapshotView === "html" && literature.snapshot_html_file_id ? (
                  <>
                    <div className="tm-help" style={{ marginBottom: 6 }}>
                      已启用严格隔离沙箱（禁止脚本执行，仅加载本地化图片，零外联请求）。
                    </div>
                    <iframe
                      title={`网页快照 - ${literature.title}`}
                      className="tm-snapshot-frame"
                      src={literatureApi.snapshotHtmlUrl(literature.id)}
                      sandbox="allow-same-origin"
                      referrerPolicy="no-referrer"
                    />
                  </>
                ) : (
                  <pre className="tm-pre" style={{ maxHeight: 360 }}>
                    {snapshot?.markdown || "无 Markdown 快照正文"}
                  </pre>
                )}
              </div>
            )}
          </>
        )}

        {tab === "notes" && (
          <>
            <div className="tm-space-between">
              <span className="tm-help">笔记内容自动同步至中文 FTS5 全文检索索引</span>
              <button
                type="button"
                className="tm-btn tm-btn-primary tm-btn-sm"
                onClick={openNewNote}
              >
                <IconPlus size={13} />
                新建笔记
              </button>
            </div>

            {noteFormOpen && (
              <form
                onSubmit={handleNoteSubmit}
                className="tm-card"
                style={{ display: "flex", flexDirection: "column", gap: 8 }}
              >
                <div className="tm-card-title">
                  {editingNote ? `编辑笔记 (v${editingNote.version})` : "新建文献笔记"}
                </div>
                <div className="tm-row-flex">
                  <input
                    className="tm-input"
                    value={noteTitle}
                    onChange={(e) => setNoteTitle(e.target.value)}
                    placeholder="笔记标题（可选）"
                    maxLength={300}
                  />
                  <select
                    className="tm-select"
                    style={{ width: 150 }}
                    value={noteType}
                    onChange={(e) => setNoteType(e.target.value as NoteType)}
                  >
                    {(Object.keys(NOTE_TYPE_LABELS) as NoteType[]).map((nt) => (
                      <option key={nt} value={nt}>
                        {NOTE_TYPE_LABELS[nt]}
                      </option>
                    ))}
                  </select>
                </div>
                <textarea
                  className="tm-textarea"
                  rows={5}
                  value={noteContent}
                  onChange={(e) => setNoteContent(e.target.value)}
                  placeholder="记录核心议题、理论视角、研究方法、主要结论、研究局限与本文切入点…"
                  required
                />
                <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
                  <button
                    type="button"
                    className="tm-btn tm-btn-secondary tm-btn-sm"
                    disabled={noteBusy}
                    onClick={() => {
                      setNoteFormOpen(false);
                      setEditingNote(null);
                    }}
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    className="tm-btn tm-btn-primary tm-btn-sm"
                    disabled={noteBusy}
                  >
                    {noteBusy ? "保存中…" : "保存笔记"}
                  </button>
                </div>
              </form>
            )}

            {notesLoading ? (
              <div className="tm-help">正在加载笔记…</div>
            ) : notes.length === 0 ? (
              <div className="tm-empty">
                <IconNote size={26} />
                <div>该文献暂无笔记</div>
              </div>
            ) : (
              notes.map((n) => (
                <div key={n.id} className="tm-note-card">
                  <div className="tm-space-between">
                    <div className="tm-row-flex" style={{ gap: 6 }}>
                      <span className="tm-pill tm-pill-blue">
                        {NOTE_TYPE_LABELS[n.note_type] || n.note_type}
                      </span>
                      <strong>{n.title || "无标题笔记"}</strong>
                      <span className="tm-help tm-mono">v{n.version}</span>
                    </div>
                    <div className="tm-row-flex" style={{ gap: 2 }}>
                      <button
                        type="button"
                        className="tm-icon-btn"
                        title="编辑笔记"
                        onClick={() => openEditNote(n)}
                      >
                        <IconEdit size={13} />
                      </button>
                      <button
                        type="button"
                        className="tm-icon-btn danger"
                        title="删除笔记"
                        onClick={() =>
                          onRequestDelete({
                            title: "删除文献笔记",
                            targetType: "文献笔记",
                            targetName: n.title || n.content.slice(0, 30),
                            consequence: "删除后笔记内容将从数据库与中文全文索引中永久移除。",
                            onConfirm: async () => {
                              await notesApi.delete(n.id, n.version);
                              await loadNotes(literature.id);
                              onToast("success", "已删除文献笔记");
                            },
                          })
                        }
                      >
                        <IconTrash size={13} />
                      </button>
                    </div>
                  </div>
                  <div style={{ whiteSpace: "pre-wrap", color: "var(--text-primary)" }}>
                    {n.content}
                  </div>
                  <div className="tm-help">
                    更新：{n.updated_by} · {formatDateTime(n.updated_at)}
                  </div>
                </div>
              ))
            )}
          </>
        )}

        {tab === "annotations" && (
          <>
            <div className="tm-space-between">
              <span className="tm-help">结构化存储，不修改原始 PDF 字节流（内置阅读器将在 Slice 3 接入）</span>
              <button
                type="button"
                className="tm-btn tm-btn-primary tm-btn-sm"
                onClick={openNewAnn}
              >
                <IconPlus size={13} />
                新增批注
              </button>
            </div>

            {annFormOpen && (
              <form
                onSubmit={handleAnnSubmit}
                className="tm-card"
                style={{ display: "flex", flexDirection: "column", gap: 8 }}
              >
                <div className="tm-card-title">
                  {editingAnn ? `编辑第 ${editingAnn.page_number} 页批注` : "新增结构化 PDF 批注"}
                </div>
                {!editingAnn && (
                  <div className="tm-form-grid">
                    <div className="tm-field">
                      <label className="tm-label">页码 *</label>
                      <input
                        type="number"
                        min={1}
                        className="tm-input"
                        value={annPage}
                        onChange={(e) => setAnnPage(e.target.value)}
                        required
                      />
                    </div>
                    <div className="tm-field">
                      <label className="tm-label">关联文件</label>
                      <select
                        className="tm-select"
                        value={annFileId}
                        onChange={(e) => setAnnFileId(e.target.value)}
                      >
                        <option value="">默认主文件</option>
                        {literature.files.map((f) => (
                          <option key={f.id} value={f.id}>
                            {f.original_filename}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}

                <div className="tm-field">
                  <label className="tm-label">高亮颜色</label>
                  <div className="tm-color-swatches">
                    {ANNOTATION_COLORS.map((c) => (
                      <button
                        key={c.id}
                        type="button"
                        className={`tm-check-pill ${annColor === c.id ? "checked" : ""}`}
                        onClick={() => setAnnColor(c.id)}
                      >
                        <span
                          className="tm-tag-dot"
                          style={{ background: c.hex, border: "1px solid #cbd5e1" }}
                        />
                        {c.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="tm-field">
                  <label className="tm-label">原文摘录</label>
                  <textarea
                    className="tm-textarea"
                    rows={2}
                    value={annQuote}
                    onChange={(e) => setAnnQuote(e.target.value)}
                    placeholder="粘贴 PDF 原文高亮摘录…"
                  />
                </div>

                <div className="tm-field">
                  <label className="tm-label">批注心得</label>
                  <textarea
                    className="tm-textarea"
                    rows={2}
                    value={annComment}
                    onChange={(e) => setAnnComment(e.target.value)}
                    placeholder="填写研究批注或引用思路…"
                  />
                </div>

                <div className="tm-row-flex" style={{ justifyContent: "flex-end" }}>
                  <button
                    type="button"
                    className="tm-btn tm-btn-secondary tm-btn-sm"
                    disabled={annBusy}
                    onClick={() => {
                      setAnnFormOpen(false);
                      setEditingAnn(null);
                    }}
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    className="tm-btn tm-btn-primary tm-btn-sm"
                    disabled={annBusy}
                  >
                    {annBusy ? "保存中…" : "保存批注"}
                  </button>
                </div>
              </form>
            )}

            {annsLoading ? (
              <div className="tm-help">正在加载 PDF 批注…</div>
            ) : annotations.length === 0 ? (
              <div className="tm-empty">
                <IconHighlighter size={26} />
                <div>该文献暂无 PDF 批注</div>
              </div>
            ) : (
              annotations.map((a) => (
                <div key={a.id} className="tm-note-card">
                  <div className="tm-space-between">
                    <div className="tm-row-flex">
                      <span className="tm-pill tm-pill-neutral">第 {a.page_number} 页</span>
                      <span className="tm-help tm-mono">v{a.version}</span>
                    </div>
                    <div className="tm-row-flex" style={{ gap: 2 }}>
                      <button
                        type="button"
                        className="tm-icon-btn"
                        title="编辑批注"
                        onClick={() => openEditAnn(a)}
                      >
                        <IconEdit size={13} />
                      </button>
                      <button
                        type="button"
                        className="tm-icon-btn danger"
                        title="删除批注"
                        onClick={() =>
                          onRequestDelete({
                            title: "删除 PDF 批注",
                            targetType: "PDF 批注",
                            targetName: `第 ${a.page_number} 页${
                              a.quoted_text ? `「${a.quoted_text.slice(0, 24)}」` : ""
                            }`,
                            consequence: "删除后该批注记录将被永久移除（不会改动原始 PDF 文件）。",
                            onConfirm: async () => {
                              await annotationsApi.delete(a.id, a.version);
                              await loadAnnotations(literature.id);
                              onToast("success", "已删除 PDF 批注");
                            },
                          })
                        }
                      >
                        <IconTrash size={13} />
                      </button>
                    </div>
                  </div>
                  {a.quoted_text && (
                    <div
                      className="tm-ann-quote"
                      style={{ background: annotationColorToBg(a.color) }}
                    >
                      {a.quoted_text}
                    </div>
                  )}
                  {a.comment && <div style={{ whiteSpace: "pre-wrap" }}>{a.comment}</div>}
                  <div className="tm-help">
                    更新：{a.updated_by} · {formatDateTime(a.updated_at)}
                  </div>
                </div>
              ))
            )}
          </>
        )}
      </div>
    </aside>
  );
}
