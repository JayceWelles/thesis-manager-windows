import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { literatureApi } from "../api/endpoints";
import type {
  CollectionResponse,
  DuplicateConflictDetails,
  DuplicateItemResponse,
  ItemType,
  LiteratureResponse,
  ReadingStatus,
  TagResponse,
  VersionConflictDetails,
} from "../types/api";
import {
  buildCustomMetadataPayload,
  type CustomMetadataFormState,
  filterValidTaxonomyIds,
  initCustomMetadataState,
  switchCustomMetadataItemType,
} from "../utils/customMetadata";
import {
  CUSTOM_METADATA_TEMPLATES,
  ITEM_TYPE_LABELS,
  ITEM_TYPES,
  MATCH_LEVEL_LABELS,
  READING_STATUS_LABELS,
  READING_STATUSES,
} from "../utils/format";
import { sanitizeCssColor } from "../utils/safety";
import type { ConflictState } from "./ConflictModal";
import { IconAlertTriangle, IconSearch } from "./Icons";
import { Modal } from "./Modal";

interface LiteratureFormModalProps {
  open: boolean;
  editing: LiteratureResponse | null;
  collections: CollectionResponse[];
  tags: TagResponse[];
  defaultCollectionId?: string | null;
  onClose: () => void;
  onSaved: (lit: LiteratureResponse) => void;
  onDeleted?: (id: string) => void;
  onConflict: (c: ConflictState) => void;
  onSelectExisting?: (id: string) => void;
}

function splitListInput(raw: string): string[] {
  return raw
    .split(/[,，;；\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function LiteratureFormModal({
  open,
  editing,
  collections,
  tags,
  defaultCollectionId,
  onClose,
  onSaved,
  onDeleted,
  onConflict,
  onSelectExisting,
}: LiteratureFormModalProps) {
  const [itemType, setItemType] = useState<ItemType>("journal_article");
  const [title, setTitle] = useState("");
  const [authorsText, setAuthorsText] = useState("");
  const [yearText, setYearText] = useState("");
  const [journalOrVenue, setJournalOrVenue] = useState("");
  const [volume, setVolume] = useState("");
  const [issue, setIssue] = useState("");
  const [pages, setPages] = useState("");
  const [publisher, setPublisher] = useState("");
  const [doi, setDoi] = useState("");
  const [isbn, setIsbn] = useState("");
  const [url, setUrl] = useState("");
  const [accessedDate, setAccessedDate] = useState("");
  const [language, setLanguage] = useState("zh");
  const [keywordsText, setKeywordsText] = useState("");
  const [abstract, setAbstract] = useState("");
  const [fullText, setFullText] = useState("");
  const [readingStatus, setReadingStatus] = useState<ReadingStatus>("unread");
  const [importance, setImportance] = useState(0);
  const [selectedCols, setSelectedCols] = useState<string[]>([]);
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [customMetaState, setCustomMetaState] = useState<CustomMetadataFormState>(() =>
    initCustomMetadataState("journal_article"),
  );

  const [busy, setBusy] = useState(false);
  const [dupChecking, setDupChecking] = useState(false);
  const [dupCandidates, setDupCandidates] = useState<DuplicateItemResponse[]>([]);
  const [dupCheckedClean, setDupCheckedClean] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const validColIdSet = useMemo(() => new Set(collections.map((c) => c.id)), [collections]);
  const validTagIdSet = useMemo(() => new Set(tags.map((t) => t.id)), [tags]);
  const validIdsRef = useRef({ cols: validColIdSet, tags: validTagIdSet });

  useEffect(() => {
    validIdsRef.current = { cols: validColIdSet, tags: validTagIdSet };
  }, [validColIdSet, validTagIdSet]);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setDupCandidates([]);
    setDupCheckedClean(false);
    if (editing) {
      setItemType(editing.item_type);
      setTitle(editing.title);
      setAuthorsText(editing.authors.join("；"));
      setYearText(editing.year != null ? String(editing.year) : "");
      setJournalOrVenue(editing.journal_or_venue);
      setVolume(editing.volume);
      setIssue(editing.issue);
      setPages(editing.pages);
      setPublisher(editing.publisher);
      setDoi(editing.doi);
      setIsbn(editing.isbn);
      setUrl(editing.url);
      setAccessedDate(editing.accessed_date);
      setLanguage(editing.language || "zh");
      setKeywordsText(editing.keywords.join("；"));
      setAbstract(editing.abstract);
      setFullText("");
      setReadingStatus(editing.reading_status);
      setImportance(editing.importance);
      setSelectedCols(filterValidTaxonomyIds(editing.collection_ids, validIdsRef.current.cols));
      setSelectedTags(filterValidTaxonomyIds(editing.tag_ids, validIdsRef.current.tags));
      setCustomMetaState(initCustomMetadataState(editing.item_type, editing.custom_metadata));
    } else {
      setItemType("journal_article");
      setTitle("");
      setAuthorsText("");
      setYearText("");
      setJournalOrVenue("");
      setVolume("");
      setIssue("");
      setPages("");
      setPublisher("");
      setDoi("");
      setIsbn("");
      setUrl("");
      setAccessedDate("");
      setLanguage("zh");
      setKeywordsText("");
      setAbstract("");
      setFullText("");
      setReadingStatus("unread");
      setImportance(0);
      setSelectedCols(
        defaultCollectionId
          ? filterValidTaxonomyIds([defaultCollectionId], validIdsRef.current.cols)
          : [],
      );
      setSelectedTags([]);
      setCustomMetaState(initCustomMetadataState("journal_article"));
    }
  }, [open, editing, defaultCollectionId]);

  // Prune any stale/deleted collection or tag UUIDs if taxonomy changes while modal is open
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

  const templateFields = CUSTOM_METADATA_TEMPLATES[itemType] || [];
  const preservedNonTemplateCount = Object.keys(customMetaState.preservedNonTemplate).length;

  const toggleId = (list: string[], id: string, setter: (next: string[]) => void) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleItemTypeChange = (nextType: ItemType) => {
    setItemType(nextType);
    setCustomMetaState((prev) => switchCustomMetadataItemType(prev, nextType, editing));
  };

  const handleCheckDuplicate = async () => {
    setError(null);
    setDupCheckedClean(false);
    setDupChecking(true);
    try {
      const parsedYear = yearText.trim() ? Number.parseInt(yearText.trim(), 10) : null;
      const res = await literatureApi.checkDuplicate({
        doi: doi.trim(),
        title: title.trim(),
        authors: splitListInput(authorsText),
        year: parsedYear && !Number.isNaN(parsedYear) ? parsedYear : null,
      });
      setDupCandidates(res.candidates);
      if (!res.has_duplicates) setDupCheckedClean(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "查重检测失败");
    } finally {
      setDupChecking(false);
    }
  };

  const submitForm = async (options?: {
    onDuplicate?: "detect" | "keep_both";
    overrideVersion?: number;
  }) => {
    setError(null);
    if (!title.trim()) {
      setError("请输入文献标题");
      return;
    }
    let parsedYear: number | null = null;
    if (yearText.trim()) {
      parsedYear = Number.parseInt(yearText.trim(), 10);
      if (Number.isNaN(parsedYear) || parsedYear < 1800 || parsedYear > 2100) {
        setError("出版年份须在 1800–2100 之间");
        return;
      }
    }

    const basePayload = {
      item_type: itemType,
      title: title.trim(),
      authors: splitListInput(authorsText),
      year: parsedYear,
      journal_or_venue: journalOrVenue.trim(),
      volume: volume.trim(),
      issue: issue.trim(),
      pages: pages.trim(),
      publisher: publisher.trim(),
      doi: doi.trim(),
      isbn: isbn.trim(),
      url: url.trim(),
      accessed_date: accessedDate.trim(),
      abstract,
      keywords: splitListInput(keywordsText),
      language: language.trim() || "zh",
      custom_metadata: buildCustomMetadataPayload(itemType, customMetaState),
      reading_status: readingStatus,
      importance,
      collection_ids: filterValidTaxonomyIds(selectedCols, validColIdSet),
      tag_ids: filterValidTaxonomyIds(selectedTags, validTagIdSet),
    };

    setBusy(true);
    try {
      let saved: LiteratureResponse;
      if (editing) {
        const version = options?.overrideVersion ?? editing.version;
        saved = await literatureApi.update(editing.id, {
          version,
          ...basePayload,
        });
      } else {
        saved = await literatureApi.create({
          ...basePayload,
          full_text: fullText,
          on_duplicate: options?.onDuplicate ?? "detect",
        });
      }
      onSaved(saved);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "DUPLICATE_DETECTED") {
        const details = err.details as DuplicateConflictDetails;
        setDupCandidates(details.candidates || []);
        setError(err.message);
      } else if (
        err instanceof ApiError &&
        err.status === 409 &&
        err.code === "VERSION_CONFLICT" &&
        editing
      ) {
        onConflict({
          resourceLabel: `文献《${editing.title}》`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: {
            title: basePayload.title,
            authors: basePayload.authors,
            year: basePayload.year,
            reading_status: basePayload.reading_status,
          },
          onReloadLatest: async () => {
            try {
              const latest = await literatureApi.get(editing.id);
              onSaved(latest);
              onClose();
            } catch (reloadErr) {
              if (reloadErr instanceof ApiError && reloadErr.status === 404) {
                onDeleted?.(editing.id);
                onClose();
              }
              throw reloadErr;
            }
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await submitForm({ overrideVersion: latestV });
          },
        });
      } else {
        setError(err instanceof Error ? err.message : "保存文献失败");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitForm({ onDuplicate: "detect" });
  };

  return (
    <Modal
      open={open}
      size="lg"
      title={editing ? `编辑文献元数据（v${editing.version}）` : "新建文献条目"}
      subtitle={
        editing
          ? "保存时自动附带版本号与 If-Match 乐观锁，防止并发覆盖"
          : "支持学术论文、政策法规、访谈实录、涉企案例等全部元数据模型"
      }
      onClose={() => !busy && onClose()}
      footer={
        <>
          {!editing && (
            <button
              type="button"
              className="tm-btn tm-btn-secondary"
              style={{ marginRight: "auto" }}
              disabled={dupChecking || (!title.trim() && !doi.trim())}
              onClick={handleCheckDuplicate}
            >
              <IconSearch size={14} />
              {dupChecking ? "查重中…" : "查重检测"}
            </button>
          )}
          <button
            type="button"
            className="tm-btn tm-btn-secondary"
            disabled={busy}
            onClick={onClose}
          >
            取消
          </button>
          <button
            type="submit"
            form="tm-lit-form"
            className="tm-btn tm-btn-primary"
            disabled={busy}
          >
            {busy ? "保存中…" : editing ? "保存更改" : "创建文献"}
          </button>
        </>
      }
    >
      <form id="tm-lit-form" onSubmit={handleSubmit} className="tm-form-grid">
        <div className="tm-field tm-field-full">
          <label className="tm-label">文献标题 *</label>
          <input
            className="tm-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="请输入文献完整题名"
            maxLength={1000}
            required
            autoFocus
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">文献类型</label>
          <select
            className="tm-select"
            value={itemType}
            onChange={(e) => handleItemTypeChange(e.target.value as ItemType)}
          >
            {ITEM_TYPES.map((t) => (
              <option key={t} value={t}>
                {ITEM_TYPE_LABELS[t]}
              </option>
            ))}
          </select>
        </div>

        <div className="tm-field">
          <label className="tm-label">作者（逗号或分号分隔）</label>
          <input
            className="tm-input"
            value={authorsText}
            onChange={(e) => setAuthorsText(e.target.value)}
            placeholder="例如：李明华；李明"
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">出版年份</label>
          <input
            type="number"
            className="tm-input"
            value={yearText}
            onChange={(e) => setYearText(e.target.value)}
            placeholder="例如：2025"
            min={1800}
            max={2100}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">期刊 / 会议 / 出处</label>
          <input
            className="tm-input"
            value={journalOrVenue}
            onChange={(e) => setJournalOrVenue(e.target.value)}
            placeholder="例如：中国行政管理 / 公共管理学报"
            maxLength={500}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">卷 / 期 / 页码</label>
          <div className="tm-row-flex">
            <input
              className="tm-input"
              value={volume}
              onChange={(e) => setVolume(e.target.value)}
              placeholder="卷"
              maxLength={64}
            />
            <input
              className="tm-input"
              value={issue}
              onChange={(e) => setIssue(e.target.value)}
              placeholder="期"
              maxLength={64}
            />
            <input
              className="tm-input"
              value={pages}
              onChange={(e) => setPages(e.target.value)}
              placeholder="页码如 12-24"
              maxLength={64}
            />
          </div>
        </div>

        <div className="tm-field">
          <label className="tm-label">出版社 / 授予单位</label>
          <input
            className="tm-input"
            value={publisher}
            onChange={(e) => setPublisher(e.target.value)}
            maxLength={300}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">DOI</label>
          <input
            className="tm-input tm-mono"
            value={doi}
            onChange={(e) => setDoi(e.target.value)}
            placeholder="10.xxxx/..."
            maxLength={256}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">ISBN</label>
          <input
            className="tm-input tm-mono"
            value={isbn}
            onChange={(e) => setIsbn(e.target.value)}
            maxLength={64}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">来源链接 URL</label>
          <input
            className="tm-input"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://..."
            maxLength={2048}
          />
        </div>

        <div className="tm-field">
          <label className="tm-label">访问/获取日期 & 语言</label>
          <div className="tm-row-flex">
            <input
              className="tm-input"
              value={accessedDate}
              onChange={(e) => setAccessedDate(e.target.value)}
              placeholder="YYYY-MM-DD"
              maxLength={32}
            />
            <select
              className="tm-select"
              style={{ width: 110 }}
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              <option value="zh">中文 (zh)</option>
              <option value="en">英文 (en)</option>
              <option value="other">其他</option>
            </select>
          </div>
        </div>

        <div className="tm-field">
          <label className="tm-label">阅读状态</label>
          <select
            className="tm-select"
            value={readingStatus}
            onChange={(e) => setReadingStatus(e.target.value as ReadingStatus)}
          >
            {READING_STATUSES.map((s) => (
              <option key={s} value={s}>
                {READING_STATUS_LABELS[s]}
              </option>
            ))}
          </select>
        </div>

        <div className="tm-field">
          <label className="tm-label">重要度星级（0–5）</label>
          <select
            className="tm-select"
            value={importance}
            onChange={(e) => setImportance(Number(e.target.value))}
          >
            {[0, 1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n === 0 ? "未评星" : `${"★".repeat(n)} (${n} 星)`}
              </option>
            ))}
          </select>
        </div>

        <div className="tm-field tm-field-full">
          <label className="tm-label">关键词（逗号或分号分隔）</label>
          <input
            className="tm-input"
            value={keywordsText}
            onChange={(e) => setKeywordsText(e.target.value)}
            placeholder="例如：营商环境；涉企网络生态；敏捷治理；临江"
          />
        </div>

        <div className="tm-field tm-field-full">
          <label className="tm-label">摘要</label>
          <textarea
            className="tm-textarea"
            value={abstract}
            onChange={(e) => setAbstract(e.target.value)}
            rows={3}
            maxLength={20000}
          />
        </div>

        {!editing && (
          <div className="tm-field tm-field-full">
            <label className="tm-label">全文文本（可选，自动写入中文 FTS5 全文索引）</label>
            <textarea
              className="tm-textarea"
              value={fullText}
              onChange={(e) => setFullText(e.target.value)}
              rows={2}
              placeholder="可粘贴访谈摘录、政策正文或调研材料全文，便于中文全文检索"
            />
          </div>
        )}

        {/* Non-traditional academic metadata fields */}
        {templateFields.length > 0 && (
          <div className="tm-field tm-field-full">
            <div className="tm-card" style={{ background: "#f8fafc" }}>
              <div className="tm-card-title">
                {ITEM_TYPE_LABELS[itemType]}专属元数据
              </div>
              <div className="tm-form-grid">
                {templateFields.map((tf) => (
                  <div key={tf.key} className="tm-field">
                    <label className="tm-label">{tf.label}</label>
                    <input
                      className="tm-input"
                      value={customMetaState.templateDraft[tf.key] || ""}
                      onChange={(e) => {
                        const nextVal = e.target.value;
                        setCustomMetaState((prev) => {
                          const nextDirty = new Set(prev.dirtyTemplateKeys);
                          nextDirty.add(tf.key);
                          return {
                            ...prev,
                            templateDraft: { ...prev.templateDraft, [tf.key]: nextVal },
                            dirtyTemplateKeys: nextDirty,
                          };
                        });
                      }}
                      placeholder={tf.placeholder}
                    />
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {preservedNonTemplateCount > 0 && (
          <div className="tm-field tm-field-full">
            <div className="tm-help">
              已保留 {preservedNonTemplateCount} 项扩展自定义元数据字段（保存时原样保留布尔、数值及结构化 JSON 类型）。
            </div>
          </div>
        )}

        {/* Collections & Tags */}
        {collections.length > 0 && (
          <div className="tm-field tm-field-full">
            <label className="tm-label">所属分类文件夹</label>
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
          <div className="tm-field tm-field-full">
            <label className="tm-label">标签</label>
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

        {dupCheckedClean && (
          <div className="tm-field tm-field-full">
            <div className="tm-alert tm-alert-success">查重通过：文献库中未发现重复条目。</div>
          </div>
        )}

        {dupCandidates.length > 0 && (
          <div className="tm-field tm-field-full">
            <div className="tm-warning-banner" style={{ flexDirection: "column", gap: 8 }}>
              <div className="tm-row-flex" style={{ fontWeight: 600 }}>
                <IconAlertTriangle size={16} />
                检测到 {dupCandidates.length} 条疑似重复文献
              </div>
              {dupCandidates.map((c) => (
                <div
                  key={c.literature_id}
                  className="tm-space-between"
                  style={{
                    background: "#ffffff",
                    padding: "6px 10px",
                    borderRadius: 6,
                    border: "1px solid var(--warning-border)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>{c.title}</div>
                    <div className="tm-help">
                      {MATCH_LEVEL_LABELS[c.match_level] || c.match_level} · 相似度{" "}
                      {Math.round(c.similarity * 100)}%
                      {c.year ? ` · ${c.year}` : ""}
                      {c.doi ? ` · DOI: ${c.doi}` : ""}
                    </div>
                  </div>
                  {onSelectExisting && (
                    <button
                      type="button"
                      className="tm-btn tm-btn-secondary tm-btn-sm"
                      onClick={() => {
                        onSelectExisting(c.literature_id);
                        onClose();
                      }}
                    >
                      查看已有条目
                    </button>
                  )}
                </div>
              ))}
              {!editing && (
                <div>
                  <button
                    type="button"
                    className="tm-btn tm-btn-primary tm-btn-sm"
                    disabled={busy}
                    onClick={() => void submitForm({ onDuplicate: "keep_both" })}
                  >
                    仍要保留两份并创建
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {error && (
          <div className="tm-field tm-field-full">
            <div className="tm-alert tm-alert-error">{error}</div>
          </div>
        )}
      </form>
    </Modal>
  );
}
