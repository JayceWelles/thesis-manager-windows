import { useMemo, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { collectionsApi, tagsApi } from "../api/endpoints";
import type {
  CollectionResponse,
  ReadingStatus,
  TagResponse,
  VersionConflictDetails,
} from "../types/api";
import {
  PRESET_TAG_COLORS,
  READING_STATUS_LABELS,
  READING_STATUSES,
} from "../utils/format";
import { sanitizeCssColor } from "../utils/safety";
import type { ConfirmDeleteRequest } from "./ConfirmDeleteModal";
import type { ConflictState } from "./ConflictModal";
import {
  IconBook,
  IconChevronDown,
  IconChevronRight,
  IconEdit,
  IconFolder,
  IconPlus,
  IconTrash,
} from "./Icons";
import { Modal } from "./Modal";

interface SidebarProps {
  collections: CollectionResponse[];
  tags: TagResponse[];
  totalCount: number;
  selectedCollectionId: string | null;
  selectedTagId: string | null;
  selectedReadingStatus: ReadingStatus | null;
  onSelectAll: () => void;
  onSelectCollection: (id: string | null) => void;
  onSelectTag: (id: string | null) => void;
  onSelectReadingStatus: (status: ReadingStatus | null) => void;
  onRefreshTaxonomy: () => Promise<void>;
  onRequestDelete: (req: ConfirmDeleteRequest) => void;
  onConflict: (c: ConflictState) => void;
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

interface TreeNode {
  col: CollectionResponse;
  children: TreeNode[];
}

function buildCollectionTree(collections: CollectionResponse[]): TreeNode[] {
  const map = new Map<string, TreeNode>();
  for (const col of collections) {
    map.set(col.id, { col, children: [] });
  }
  const roots: TreeNode[] = [];
  for (const col of collections) {
    const node = map.get(col.id)!;
    if (col.parent_id && map.has(col.parent_id) && col.parent_id !== col.id) {
      map.get(col.parent_id)!.children.push(node);
    } else {
      roots.push(node);
    }
  }
  // Cycle-safety guard: promote any detached cycle component to root so nodes never vanish
  const reachable = new Set<string>();
  const walk = (node: TreeNode) => {
    if (reachable.has(node.col.id)) return;
    reachable.add(node.col.id);
    for (const child of node.children) walk(child);
  };
  for (const r of roots) walk(r);
  for (const col of collections) {
    if (!reachable.has(col.id)) {
      const detached = map.get(col.id)!;
      roots.push(detached);
      walk(detached);
    }
  }
  return roots;
}

function collectDescendantIds(collections: CollectionResponse[], rootId: string): Set<string> {
  const result = new Set<string>([rootId]);
  let added = true;
  while (added) {
    added = false;
    for (const c of collections) {
      if (c.parent_id && result.has(c.parent_id) && !result.has(c.id)) {
        result.add(c.id);
        added = true;
      }
    }
  }
  return result;
}

export function Sidebar({
  collections,
  tags,
  totalCount,
  selectedCollectionId,
  selectedTagId,
  selectedReadingStatus,
  onSelectAll,
  onSelectCollection,
  onSelectTag,
  onSelectReadingStatus,
  onRefreshTaxonomy,
  onRequestDelete,
  onConflict,
  onToast,
}: SidebarProps) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  // Collection modal state
  const [colModalOpen, setColModalOpen] = useState(false);
  const [editingCol, setEditingCol] = useState<CollectionResponse | null>(null);
  const [colName, setColName] = useState("");
  const [colParentId, setColParentId] = useState<string>("");
  const [colDesc, setColDesc] = useState("");
  const [colSort, setColSort] = useState("0");
  const [colBusy, setColBusy] = useState(false);
  const [colError, setColError] = useState<string | null>(null);

  // Tag modal state
  const [tagModalOpen, setTagModalOpen] = useState(false);
  const [editingTag, setEditingTag] = useState<TagResponse | null>(null);
  const [tagName, setTagName] = useState("");
  const [tagColor, setTagColor] = useState("#2563eb");
  const [tagBusy, setTagBusy] = useState(false);
  const [tagError, setTagError] = useState<string | null>(null);

  const tree = useMemo(() => buildCollectionTree(collections), [collections]);

  const forbiddenParents = useMemo(() => {
    if (!editingCol) return new Set<string>();
    return collectDescendantIds(collections, editingCol.id);
  }, [collections, editingCol]);

  const openCreateCollection = (parentId: string | null = null) => {
    setEditingCol(null);
    setColName("");
    setColParentId(parentId || "");
    setColDesc("");
    setColSort("0");
    setColError(null);
    setColModalOpen(true);
  };

  const openEditCollection = (col: CollectionResponse) => {
    setEditingCol(col);
    setColName(col.name);
    setColParentId(col.parent_id || "");
    setColDesc(col.description || "");
    setColSort(String(col.sort_order));
    setColError(null);
    setColModalOpen(true);
  };

  const submitCollection = async (overrideVersion?: number) => {
    if (!colName.trim()) {
      setColError("请输入分类名称");
      return;
    }
    const sortOrder = Number.parseInt(colSort, 10);
    if (Number.isNaN(sortOrder)) {
      setColError("排序权重必须为整数");
      return;
    }
    setColBusy(true);
    setColError(null);
    try {
      if (editingCol) {
        const version = overrideVersion ?? editingCol.version;
        await collectionsApi.update(editingCol.id, {
          version,
          name: colName.trim(),
          parent_id: colParentId || null,
          description: colDesc,
          sort_order: sortOrder,
        });
        onToast("success", `已更新分类「${colName.trim()}」`);
      } else {
        const created = await collectionsApi.create({
          name: colName.trim(),
          parent_id: colParentId || null,
          description: colDesc,
          sort_order: sortOrder,
        });
        if (created.parent_id) {
          setExpanded((prev) => ({ ...prev, [created.parent_id!]: true }));
        }
        onToast("success", `已新建分类「${created.name}」`);
      }
      setColModalOpen(false);
      await onRefreshTaxonomy();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "VERSION_CONFLICT" && editingCol) {
        onConflict({
          resourceLabel: `分类「${editingCol.name}」`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: { name: colName.trim(), description: colDesc },
          onReloadLatest: async () => {
            await onRefreshTaxonomy();
            setColModalOpen(false);
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await submitCollection(latestV);
          },
        });
      } else {
        setColError(err instanceof Error ? err.message : "保存分类失败");
      }
    } finally {
      setColBusy(false);
    }
  };

  const handleCollectionFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitCollection();
  };

  const openCreateTag = () => {
    setEditingTag(null);
    setTagName("");
    setTagColor(PRESET_TAG_COLORS[0]);
    setTagError(null);
    setTagModalOpen(true);
  };

  const openEditTag = (tag: TagResponse) => {
    setEditingTag(tag);
    setTagName(tag.name);
    setTagColor(sanitizeCssColor(tag.color, "#2563eb"));
    setTagError(null);
    setTagModalOpen(true);
  };

  const submitTag = async (overrideVersion?: number) => {
    if (!tagName.trim()) {
      setTagError("请输入标签名称");
      return;
    }
    setTagBusy(true);
    setTagError(null);
    try {
      if (editingTag) {
        const version = overrideVersion ?? editingTag.version;
        await tagsApi.update(editingTag.id, {
          version,
          name: tagName.trim(),
          color: sanitizeCssColor(tagColor, "#2563eb"),
        });
        onToast("success", `已更新标签「${tagName.trim()}」`);
      } else {
        const created = await tagsApi.create({
          name: tagName.trim(),
          color: sanitizeCssColor(tagColor, "#2563eb"),
        });
        onToast("success", `已新建标签「${created.name}」`);
      }
      setTagModalOpen(false);
      await onRefreshTaxonomy();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "VERSION_CONFLICT" && editingTag) {
        onConflict({
          resourceLabel: `标签「${editingTag.name}」`,
          message: err.message,
          details: err.details as VersionConflictDetails,
          localChanges: { name: tagName.trim(), color: tagColor },
          onReloadLatest: async () => {
            await onRefreshTaxonomy();
            setTagModalOpen(false);
          },
          onForceSaveWithLatestVersion: async (latestV) => {
            await submitTag(latestV);
          },
        });
      } else {
        setTagError(err instanceof Error ? err.message : "保存标签失败");
      }
    } finally {
      setTagBusy(false);
    }
  };

  const handleTagFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitTag();
  };

  const renderTreeNodes = (nodes: TreeNode[], depth = 0, ancestry = new Set<string>()) =>
    nodes.map((node) => {
      const { col, children } = node;
      if (ancestry.has(col.id)) return null;
      const nextAncestry = new Set(ancestry);
      nextAncestry.add(col.id);
      const visibleChildren = children.filter((c) => !nextAncestry.has(c.col.id));
      const hasChildren = visibleChildren.length > 0;
      const isExpanded = expanded[col.id] ?? true;
      const isActive = selectedCollectionId === col.id;

      return (
        <div key={col.id}>
          <div
            className={`tm-tree-row ${isActive ? "active" : ""}`}
            style={{ paddingLeft: 4 + depth * 14 }}
          >
            <button
              type="button"
              className="tm-tree-toggle"
              onClick={() =>
                hasChildren && setExpanded((prev) => ({ ...prev, [col.id]: !isExpanded }))
              }
              aria-label={hasChildren ? (isExpanded ? "折叠分类" : "展开分类") : undefined}
              style={{ visibility: hasChildren ? "visible" : "hidden" }}
            >
              {isExpanded ? <IconChevronDown size={13} /> : <IconChevronRight size={13} />}
            </button>

            <button
              type="button"
              className="tm-tree-main"
              onClick={() => onSelectCollection(isActive ? null : col.id)}
              title={col.description ? `${col.name} — ${col.description}` : col.name}
            >
              <IconFolder size={14} style={{ flexShrink: 0 }} />
              <span className="tm-side-label">{col.name}</span>
            </button>

            <div className="tm-tree-actions">
              <button
                type="button"
                className="tm-icon-btn"
                title="新建子分类"
                onClick={(e) => {
                  e.stopPropagation();
                  openCreateCollection(col.id);
                }}
              >
                <IconPlus size={13} />
              </button>
              <button
                type="button"
                className="tm-icon-btn"
                title="编辑分类"
                onClick={(e) => {
                  e.stopPropagation();
                  openEditCollection(col);
                }}
              >
                <IconEdit size={13} />
              </button>
              <button
                type="button"
                className="tm-icon-btn danger"
                title="删除分类"
                onClick={(e) => {
                  e.stopPropagation();
                  onRequestDelete({
                    title: "删除分类文件夹",
                    targetType: "分类文件夹",
                    targetName: col.name,
                    consequence:
                      "删除后该分类及其与文献的归属关系将被永久移除（文献条目与附件本身不会被删除）。",
                    onConfirm: async () => {
                      await collectionsApi.delete(col.id, col.version);
                      if (selectedCollectionId === col.id) onSelectCollection(null);
                      await onRefreshTaxonomy();
                      onToast("success", `已删除分类「${col.name}」`);
                    },
                  });
                }}
              >
                <IconTrash size={13} />
              </button>
            </div>
          </div>
          {hasChildren && isExpanded && renderTreeNodes(visibleChildren, depth + 1, nextAncestry)}
        </div>
      );
    });

  const isAllActive = !selectedCollectionId && !selectedTagId && !selectedReadingStatus;

  return (
    <aside className="tm-sidebar" aria-label="文献分类与标签导航">
      {/* Quick Views */}
      <div className="tm-side-section">
        <div className="tm-side-header">
          <span>文献库视图</span>
        </div>
        <button
          type="button"
          className={`tm-side-item ${isAllActive ? "active" : ""}`}
          onClick={onSelectAll}
        >
          <IconBook size={14} />
          <span className="tm-side-label">全部文献</span>
          <span className="tm-help">{totalCount}</span>
        </button>

        {READING_STATUSES.map((st) => (
          <button
            key={st}
            type="button"
            className={`tm-side-item ${selectedReadingStatus === st ? "active" : ""}`}
            onClick={() => onSelectReadingStatus(selectedReadingStatus === st ? null : st)}
          >
            <span
              className="tm-tag-dot"
              style={{
                background:
                  st === "unread"
                    ? "#94a3b8"
                    : st === "skimming"
                      ? "#f59e0b"
                      : st === "deep_read"
                        ? "#2563eb"
                        : "#16a34a",
              }}
            />
            <span className="tm-side-label">{READING_STATUS_LABELS[st]}</span>
          </button>
        ))}
      </div>

      {/* Collection Tree */}
      <div className="tm-side-section">
        <div className="tm-side-header">
          <span>分类目录（{collections.length}）</span>
          <button
            type="button"
            className="tm-icon-btn"
            title="新建顶级分类"
            onClick={() => openCreateCollection(null)}
          >
            <IconPlus size={14} />
          </button>
        </div>

        {tree.length === 0 ? (
          <div className="tm-help" style={{ padding: "4px 8px" }}>
            暂无分类，点击右上角 + 创建
          </div>
        ) : (
          renderTreeNodes(tree)
        )}
      </div>

      {/* Tags */}
      <div className="tm-side-section">
        <div className="tm-side-header">
          <span>标签（{tags.length}）</span>
          <button
            type="button"
            className="tm-icon-btn"
            title="新建标签"
            onClick={openCreateTag}
          >
            <IconPlus size={14} />
          </button>
        </div>

        {tags.length === 0 ? (
          <div className="tm-help" style={{ padding: "4px 8px" }}>
            暂无标签，点击右上角 + 创建
          </div>
        ) : (
          tags.map((tag) => {
            const isActive = selectedTagId === tag.id;
            return (
              <div key={tag.id} className={`tm-tag-row ${isActive ? "active" : ""}`}>
                <button
                  type="button"
                  className="tm-tree-main"
                  onClick={() => onSelectTag(isActive ? null : tag.id)}
                >
                  <span
                    className="tm-tag-dot"
                    style={{ background: sanitizeCssColor(tag.color, "#2563eb") }}
                  />
                  <span className="tm-side-label">{tag.name}</span>
                </button>
                <div className="tm-tree-actions">
                  <button
                    type="button"
                    className="tm-icon-btn"
                    title="编辑标签"
                    onClick={() => openEditTag(tag)}
                  >
                    <IconEdit size={13} />
                  </button>
                  <button
                    type="button"
                    className="tm-icon-btn danger"
                    title="删除标签"
                    onClick={() =>
                      onRequestDelete({
                        title: "删除标签",
                        targetType: "标签",
                        targetName: tag.name,
                        consequence: "删除后该标签将从所有关联文献中移除。",
                        onConfirm: async () => {
                          await tagsApi.delete(tag.id, tag.version);
                          if (selectedTagId === tag.id) onSelectTag(null);
                          await onRefreshTaxonomy();
                          onToast("success", `已删除标签「${tag.name}」`);
                        },
                      })
                    }
                  >
                    <IconTrash size={13} />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Collection Create/Edit Modal */}
      <Modal
        open={colModalOpen}
        size="sm"
        title={editingCol ? "编辑分类文件夹" : "新建分类文件夹"}
        onClose={() => !colBusy && setColModalOpen(false)}
        footer={
          <>
            <button
              type="button"
              className="tm-btn tm-btn-secondary"
              disabled={colBusy}
              onClick={() => setColModalOpen(false)}
            >
              取消
            </button>
            <button
              type="submit"
              form="tm-col-form"
              className="tm-btn tm-btn-primary"
              disabled={colBusy}
            >
              {colBusy ? "保存中…" : "保存"}
            </button>
          </>
        }
      >
        <form
          id="tm-col-form"
          onSubmit={handleCollectionFormSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 10 }}
        >
          <div className="tm-field">
            <label className="tm-label">分类名称 *</label>
            <input
              className="tm-input"
              value={colName}
              onChange={(e) => setColName(e.target.value)}
              placeholder="例如：敏捷治理理论 / 临江区调研资料"
              maxLength={200}
              required
              autoFocus
            />
          </div>
          <div className="tm-field">
            <label className="tm-label">上级分类</label>
            <select
              className="tm-select"
              value={colParentId}
              onChange={(e) => setColParentId(e.target.value)}
            >
              <option value="">（无 — 顶级分类）</option>
              {collections
                .filter((c) => !forbiddenParents.has(c.id))
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
            </select>
          </div>
          <div className="tm-field">
            <label className="tm-label">分类说明</label>
            <textarea
              className="tm-textarea"
              value={colDesc}
              onChange={(e) => setColDesc(e.target.value)}
              placeholder="可选描述该课题分类收集范围"
              rows={2}
              maxLength={2000}
            />
          </div>
          <div className="tm-field">
            <label className="tm-label">排序权重（越小越靠前）</label>
            <input
              type="number"
              className="tm-input"
              value={colSort}
              onChange={(e) => setColSort(e.target.value)}
            />
          </div>
          {colError && <div className="tm-alert tm-alert-error">{colError}</div>}
        </form>
      </Modal>

      {/* Tag Create/Edit Modal */}
      <Modal
        open={tagModalOpen}
        size="sm"
        title={editingTag ? "编辑标签" : "新建标签"}
        onClose={() => !tagBusy && setTagModalOpen(false)}
        footer={
          <>
            <button
              type="button"
              className="tm-btn tm-btn-secondary"
              disabled={tagBusy}
              onClick={() => setTagModalOpen(false)}
            >
              取消
            </button>
            <button
              type="submit"
              form="tm-tag-form"
              className="tm-btn tm-btn-primary"
              disabled={tagBusy}
            >
              {tagBusy ? "保存中…" : "保存"}
            </button>
          </>
        }
      >
        <form
          id="tm-tag-form"
          onSubmit={handleTagFormSubmit}
          style={{ display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div className="tm-field">
            <label className="tm-label">标签名称 *</label>
            <input
              className="tm-input"
              value={tagName}
              onChange={(e) => setTagName(e.target.value)}
              placeholder="例如：核心必引 / 政策原文 / 实证数据"
              maxLength={100}
              required
              autoFocus
            />
          </div>
          <div className="tm-field">
            <label className="tm-label">标签颜色</label>
            <div className="tm-color-swatches">
              {PRESET_TAG_COLORS.map((hex) => (
                <button
                  key={hex}
                  type="button"
                  className={`tm-swatch ${tagColor.toLowerCase() === hex ? "selected" : ""}`}
                  style={{ background: hex }}
                  onClick={() => setTagColor(hex)}
                  aria-label={`选择颜色 ${hex}`}
                />
              ))}
              <input
                type="color"
                value={sanitizeCssColor(tagColor, "#2563eb")}
                onChange={(e) => setTagColor(e.target.value)}
                title="自定义颜色"
                style={{ width: 28, height: 24, padding: 0, border: "none", background: "none" }}
              />
            </div>
          </div>
          {tagError && <div className="tm-alert tm-alert-error">{tagError}</div>}
        </form>
      </Modal>
    </aside>
  );
}
