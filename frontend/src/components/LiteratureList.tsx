import type {
  CollectionResponse,
  ItemType,
  LiteratureResponse,
  ReadingStatus,
  SearchHitResponse,
  TagResponse,
} from "../types/api";
import {
  ITEM_TYPE_LABELS,
  ITEM_TYPES,
  READING_STATUS_LABELS,
  READING_STATUSES,
} from "../utils/format";
import { renderHighlightedSnippet, sanitizeCssColor } from "../utils/safety";
import {
  IconBook,
  IconFileText,
  IconGlobe,
  IconRefresh,
  IconSearch,
  IconStar,
  IconX,
} from "./Icons";

interface LiteratureListProps {
  mode: "list" | "search";
  loading: boolean;
  items: LiteratureResponse[];
  searchQuery: string;
  searchHits: SearchHitResponse[];
  total: number;
  limit: number;
  offset: number;
  selectedId: string | null;
  collections: CollectionResponse[];
  tags: TagResponse[];
  filterCollectionId: string | null;
  filterTagId: string | null;
  filterItemType: ItemType | "";
  filterReadingStatus: ReadingStatus | "";
  filterYear: string;
  onSelect: (id: string) => void;
  onChangeItemType: (v: ItemType | "") => void;
  onChangeReadingStatus: (v: ReadingStatus | "") => void;
  onChangeYear: (v: string) => void;
  onClearFilters: () => void;
  onClearSearch: () => void;
  onRefresh: () => void;
  onPageChange: (nextOffset: number) => void;
}

function statusPillClass(status: string): string {
  switch (status) {
    case "cited":
      return "tm-pill tm-pill-green";
    case "deep_read":
      return "tm-pill tm-pill-blue";
    case "skimming":
      return "tm-pill tm-pill-amber";
    default:
      return "tm-pill tm-pill-neutral";
  }
}

export function LiteratureList({
  mode,
  loading,
  items,
  searchQuery,
  searchHits,
  total,
  limit,
  offset,
  selectedId,
  collections,
  tags,
  filterCollectionId,
  filterTagId,
  filterItemType,
  filterReadingStatus,
  filterYear,
  onSelect,
  onChangeItemType,
  onChangeReadingStatus,
  onChangeYear,
  onClearFilters,
  onClearSearch,
  onRefresh,
  onPageChange,
}: LiteratureListProps) {
  const tagMap = new Map(tags.map((t) => [t.id, t]));
  const activeCollection = collections.find((c) => c.id === filterCollectionId);
  const activeTag = tags.find((t) => t.id === filterTagId);

  const hasFilters = Boolean(
    filterCollectionId || filterTagId || filterItemType || filterReadingStatus || filterYear,
  );

  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <section className="tm-list-pane" aria-label="文献列表与检索结果">
      {/* Toolbar & Filters */}
      <div className="tm-list-toolbar">
        <span className="tm-list-title">
          {mode === "search"
            ? "全文检索结果"
            : activeCollection
              ? activeCollection.name
              : activeTag
                ? `# ${activeTag.name}`
                : "全部文献"}
        </span>

        <select
          className="tm-filter-select"
          value={filterItemType}
          onChange={(e) => onChangeItemType(e.target.value as ItemType | "")}
          aria-label="按文献类型筛选"
        >
          <option value="">全部类型</option>
          {ITEM_TYPES.map((t) => (
            <option key={t} value={t}>
              {ITEM_TYPE_LABELS[t]}
            </option>
          ))}
        </select>

        <select
          className="tm-filter-select"
          value={filterReadingStatus}
          onChange={(e) => onChangeReadingStatus(e.target.value as ReadingStatus | "")}
          aria-label="按阅读状态筛选"
        >
          <option value="">全部状态</option>
          {READING_STATUSES.map((s) => (
            <option key={s} value={s}>
              {READING_STATUS_LABELS[s]}
            </option>
          ))}
        </select>

        <input
          type="number"
          className="tm-filter-year"
          value={filterYear}
          onChange={(e) => onChangeYear(e.target.value)}
          placeholder="年份"
          min={1800}
          max={2100}
          aria-label="按出版年份筛选"
        />

        {hasFilters && (
          <button
            type="button"
            className="tm-btn tm-btn-ghost tm-btn-sm"
            onClick={onClearFilters}
          >
            <IconX size={13} />
            清除筛选
          </button>
        )}

        <button
          type="button"
          className="tm-icon-btn"
          style={{ marginLeft: "auto" }}
          onClick={onRefresh}
          title="刷新列表"
          aria-label="刷新列表"
        >
          <IconRefresh size={15} />
        </button>
      </div>

      {/* Active Search Banner */}
      {mode === "search" && (
        <div className="tm-search-banner">
          <div className="tm-row-flex">
            <IconSearch size={14} />
            <span>
              中文全文检索：<strong>「{searchQuery}」</strong> · 命中 <strong>{total}</strong> 条
              （jieba 分词 BM25 + trigram 子串兜底）
            </span>
          </div>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            onClick={onClearSearch}
          >
            退出检索
          </button>
        </div>
      )}

      {/* List Body */}
      <div className="tm-list-scroll">
        {loading ? (
          <div className="tm-empty">正在加载文献数据…</div>
        ) : mode === "search" ? (
          searchHits.length === 0 ? (
            <div className="tm-empty">
              <IconSearch size={28} />
              <div>未找到与「{searchQuery}」匹配的文献、摘要、正文或笔记</div>
              <div className="tm-help">可尝试缩短关键词、清除左侧筛选条件，或在系统设置中重建全文索引</div>
            </div>
          ) : (
            searchHits.map((hit) => {
              const isSelected = selectedId === hit.literature_id;
              return (
                <div
                  key={hit.literature_id}
                  className={`tm-lit-row ${isSelected ? "selected" : ""}`}
                  onClick={() => onSelect(hit.literature_id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelect(hit.literature_id);
                    }
                  }}
                >
                  <div className="tm-lit-row-top">
                    <div className="tm-lit-title">
                      {hit.title_highlight
                        ? renderHighlightedSnippet(hit.title_highlight)
                        : hit.title}
                    </div>
                    <span className="tm-pill tm-pill-blue" title="相关性得分与匹配引擎">
                      {hit.matched_by === "trigram_fallback" ? "子串" : "BM25"}{" "}
                      {hit.score.toFixed(2)}
                    </span>
                  </div>
                  <div className="tm-lit-meta">
                    <span className="tm-pill tm-pill-neutral">
                      {ITEM_TYPE_LABELS[hit.item_type] || hit.item_type}
                    </span>
                    <span className={statusPillClass(hit.reading_status)}>
                      {READING_STATUS_LABELS[hit.reading_status] || hit.reading_status}
                    </span>
                    {hit.authors.length > 0 && <span>{hit.authors.slice(0, 3).join("，")}</span>}
                    {hit.year && <span>{hit.year}</span>}
                    {hit.journal_or_venue && <span>{hit.journal_or_venue}</span>}
                  </div>
                  {hit.snippet && (
                    <div className="tm-lit-snippet">{renderHighlightedSnippet(hit.snippet)}</div>
                  )}
                </div>
              );
            })
          )
        ) : items.length === 0 ? (
          <div className="tm-empty">
            <IconBook size={30} />
            <div>当前视图下暂无文献</div>
            <div className="tm-help">
              可使用顶部工具栏「上传文件」「导入题录」「网页快照」或「新建文献」添加资料
            </div>
          </div>
        ) : (
          items.map((lit) => {
            const isSelected = selectedId === lit.id;
            return (
              <div
                key={lit.id}
                className={`tm-lit-row ${isSelected ? "selected" : ""}`}
                onClick={() => onSelect(lit.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelect(lit.id);
                  }
                }}
              >
                <div className="tm-lit-row-top">
                  <div className="tm-lit-title">{lit.title}</div>
                  {lit.importance > 0 && (
                    <span
                      className="tm-row-flex"
                      style={{ gap: 1, color: "#eab308", flexShrink: 0 }}
                      title={`重要度 ${lit.importance} 星`}
                    >
                      {Array.from({ length: lit.importance }).map((_, i) => (
                        <IconStar key={i} size={12} filled />
                      ))}
                    </span>
                  )}
                </div>

                <div className="tm-lit-meta">
                  <span className="tm-pill tm-pill-neutral">
                    {ITEM_TYPE_LABELS[lit.item_type] || lit.item_type}
                  </span>
                  <span className={statusPillClass(lit.reading_status)}>
                    {READING_STATUS_LABELS[lit.reading_status] || lit.reading_status}
                  </span>
                  {lit.authors.length > 0 && (
                    <span>
                      {lit.authors.slice(0, 3).join("，")}
                      {lit.authors.length > 3 ? " 等" : ""}
                    </span>
                  )}
                  {lit.year && <span>{lit.year}</span>}
                  {lit.journal_or_venue && <span>{lit.journal_or_venue}</span>}
                </div>

                {(lit.files.length > 0 || lit.snapshot_html_file_id || lit.tag_ids.length > 0) && (
                  <div className="tm-lit-meta" style={{ marginTop: 2 }}>
                    {lit.files.length > 0 && (
                      <span className="tm-pill tm-pill-neutral">
                        <IconFileText size={11} />
                        {lit.files.length} 个附件
                      </span>
                    )}
                    {lit.snapshot_html_file_id && (
                      <span className="tm-pill tm-pill-blue">
                        <IconGlobe size={11} />
                        离线快照
                      </span>
                    )}
                    {lit.tag_ids.slice(0, 4).map((tid) => {
                      const t = tagMap.get(tid);
                      if (!t) return null;
                      return (
                        <span key={tid} className="tm-pill tm-pill-neutral">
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
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Pagination Footer */}
      <div className="tm-list-footer">
        <span>
          共 <strong>{total}</strong> 条 · 第 {currentPage} / {totalPages} 页
        </span>
        <div className="tm-row-flex">
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            disabled={offset <= 0 || loading}
            onClick={() => onPageChange(Math.max(0, offset - limit))}
          >
            上一页
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            disabled={offset + limit >= total || loading}
            onClick={() => onPageChange(offset + limit)}
          >
            下一页
          </button>
        </div>
      </div>
    </section>
  );
}
