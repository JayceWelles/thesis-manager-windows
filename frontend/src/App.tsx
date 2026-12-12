import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, setOnUnauthorized } from "./api/client";
import {
  authApi,
  collectionsApi,
  literatureApi,
  searchApi,
  systemApi,
  tagsApi,
} from "./api/endpoints";
import { AuthScreen } from "./components/AuthScreen";
import { AuditLogsView } from "./components/AuditLogsView";
import {
  ConfirmDeleteModal,
  type ConfirmDeleteRequest,
} from "./components/ConfirmDeleteModal";
import { ConflictModal, type ConflictState } from "./components/ConflictModal";
import { DetailInspector } from "./components/DetailInspector";
import {
  IconActivity,
  IconBook,
  IconGlobe,
  IconImport,
  IconLogOut,
  IconPlus,
  IconSearch,
  IconSettings,
  IconShield,
  IconUpload,
  IconX,
} from "./components/Icons";
import { LiteratureFormModal } from "./components/LiteratureFormModal";
import { LiteratureList } from "./components/LiteratureList";
import { SettingsView } from "./components/SettingsView";
import { Sidebar } from "./components/Sidebar";
import { TasksView } from "./components/TasksView";
import { ToastContainer, type ToastItem } from "./components/ToastContainer";
import {
  UploadImportModal,
  type UploadModalTab,
} from "./components/UploadImportModal";
import type {
  ActorInfoResponse,
  AsyncTaskResponse,
  CollectionResponse,
  HealthResponse,
  ItemType,
  LiteratureResponse,
  ReadingStatus,
  SearchHitResponse,
  SetupStatusResponse,
  SystemSettingsResponse,
  TagResponse,
} from "./types/api";
import { formatBytes } from "./utils/format";
import { computeActiveTaskTransition, isTaskActiveStatus } from "./utils/taskState";

type AppView = "library" | "tasks" | "audit" | "settings";

const PAGE_LIMIT = 30;

export default function App() {
  // Boot & Auth state
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatusResponse | null>(null);
  const [actor, setActor] = useState<ActorInfoResponse | null>(null);

  // Navigation
  const [view, setView] = useState<AppView>("library");

  // Taxonomy & System state
  const [collections, setCollections] = useState<CollectionResponse[]>([]);
  const [tags, setTags] = useState<TagResponse[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [settings, setSettings] = useState<SystemSettingsResponse | null>(null);
  const [activeTasksCount, setActiveTasksCount] = useState(0);

  // Filters & Search state
  const [filterCollectionId, setFilterCollectionId] = useState<string | null>(null);
  const [filterTagId, setFilterTagId] = useState<string | null>(null);
  const [filterItemType, setFilterItemType] = useState<ItemType | "">("");
  const [filterReadingStatus, setFilterReadingStatus] = useState<ReadingStatus | "">("");
  const [filterYear, setFilterYear] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [activeSearchQuery, setActiveSearchQuery] = useState("");
  const [offset, setOffset] = useState(0);

  // Literature list & detail state
  const [listLoading, setListLoading] = useState(false);
  const [items, setItems] = useState<LiteratureResponse[]>([]);
  const [searchHits, setSearchHits] = useState<SearchHitResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [allCount, setAllCount] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<LiteratureResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // Modals & Toasts
  const [litModalOpen, setLitModalOpen] = useState(false);
  const [editingLit, setEditingLit] = useState<LiteratureResponse | null>(null);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [uploadModalTab, setUploadModalTab] = useState<UploadModalTab>("single");
  const [deleteReq, setDeleteReq] = useState<ConfirmDeleteRequest | null>(null);
  const [conflict, setConflict] = useState<ConflictState | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const toastIdRef = useRef(1);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const libraryReqSeqRef = useRef(0);
  const detailReqSeqRef = useRef(0);
  const selectedIdRef = useRef<string | null>(null);
  const viewRef = useRef<AppView>("library");
  const prevActiveTasksCountRef = useRef(0);
  const libraryNeedsRefreshOnReturnRef = useRef(false);

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  const resetSessionState = useCallback(() => {
    setActor(null);
    setView("library");
    viewRef.current = "library";
    setCollections([]);
    setTags([]);
    setHealth(null);
    setSettings(null);
    setActiveTasksCount(0);
    prevActiveTasksCountRef.current = 0;
    libraryNeedsRefreshOnReturnRef.current = false;
    setSelectedId(null);
    selectedIdRef.current = null;
    setSelectedDetail(null);
    setItems([]);
    setSearchHits([]);
    setTotal(0);
    setAllCount(0);
    setSearchInput("");
    setActiveSearchQuery("");
    setDeleteReq(null);
    setConflict(null);
    setLitModalOpen(false);
    setEditingLit(null);
    setUploadModalOpen(false);
  }, []);

  const pushToast = useCallback(
    (kind: ToastItem["kind"], message: string) => {
      const id = toastIdRef.current++;
      setToasts((prev) => [...prev.slice(-4), { id, kind, message }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 4200);
    },
    [],
  );

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  // Boot check: setup-status -> /auth/me
  const checkAuthBoot = useCallback(async () => {
    setBootLoading(true);
    setBootError(null);
    try {
      const status = await authApi.setupStatus();
      setSetupStatus(status);
      if (status.initialized) {
        try {
          const me = await authApi.me();
          setActor(me);
        } catch {
          setActor(null);
        }
      } else {
        setActor(null);
      }
    } catch (err) {
      setBootError(
        err instanceof Error
          ? `无法连接本地后端服务 (127.0.0.1:8765)：${err.message}`
          : "无法连接本地后端服务",
      );
    } finally {
      setBootLoading(false);
    }
  }, []);

  useEffect(() => {
    void checkAuthBoot();
  }, [checkAuthBoot]);

  // Global 401 handler
  useEffect(() => {
    setOnUnauthorized(() => {
      resetSessionState();
      pushToast("warning", "登录会话已失效，请重新登录");
    });
    return () => setOnUnauthorized(null);
  }, [pushToast, resetSessionState]);

  // Ctrl+K shortcut focuses search bar
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setView("library");
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // Load taxonomy (collections + tags)
  const loadTaxonomy = useCallback(async () => {
    try {
      const [cols, tagList] = await Promise.all([collectionsApi.list(), tagsApi.list()]);
      setCollections(cols);
      setTags(tagList);
      setFilterCollectionId((cur) => (cur && !cols.some((c) => c.id === cur) ? null : cur));
      setFilterTagId((cur) => (cur && !tagList.some((t) => t.id === cur) ? null : cur));
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "加载分类与标签失败");
    }
  }, [pushToast]);

  // Load literature list OR Chinese full-text search results (with race guard)
  const loadLibrary = useCallback(async () => {
    if (!actor) return;
    const reqSeq = ++libraryReqSeqRef.current;
    setListLoading(true);
    let parsedYear: number | null = null;
    if (filterYear.trim() && /^\d{4}$/.test(filterYear.trim())) {
      const n = Number.parseInt(filterYear.trim(), 10);
      if (n >= 1800 && n <= 2100) {
        parsedYear = n;
      }
    }

    const filterParams = {
      item_type: filterItemType || null,
      collection_id: filterCollectionId,
      tag_id: filterTagId,
      reading_status: filterReadingStatus || null,
      year: parsedYear,
      limit: PAGE_LIMIT,
      offset,
    };

    try {
      if (activeSearchQuery.trim()) {
        const res = await searchApi.search({
          q: activeSearchQuery.trim(),
          ...filterParams,
        });
        if (reqSeq !== libraryReqSeqRef.current) return;
        setSearchHits(res.items);
        setTotal(res.total);
      } else {
        const res = await literatureApi.list(filterParams);
        if (reqSeq !== libraryReqSeqRef.current) return;
        setItems(res.items);
        setTotal(res.total);
        const noFilter =
          !filterCollectionId &&
          !filterTagId &&
          !filterItemType &&
          !filterReadingStatus &&
          parsedYear === null;
        if (noFilter) {
          setAllCount(res.total);
        }
      }
    } catch (err) {
      if (reqSeq !== libraryReqSeqRef.current) return;
      pushToast("error", err instanceof Error ? err.message : "加载文献数据失败");
    } finally {
      if (reqSeq === libraryReqSeqRef.current) {
        setListLoading(false);
      }
    }
  }, [
    actor,
    activeSearchQuery,
    filterCollectionId,
    filterTagId,
    filterItemType,
    filterReadingStatus,
    filterYear,
    offset,
    pushToast,
  ]);

  // Load selected literature full detail (with race guard and 404 cleanup)
  const loadDetail = useCallback(
    async (id: string | null) => {
      const reqSeq = ++detailReqSeqRef.current;
      if (!id) {
        setSelectedDetail(null);
        setDetailLoading(false);
        return;
      }
      setDetailLoading(true);
      try {
        const detail = await literatureApi.get(id);
        if (reqSeq !== detailReqSeqRef.current) return;
        setSelectedDetail(detail);
      } catch (err) {
        if (reqSeq !== detailReqSeqRef.current) return;
        if (err instanceof ApiError && err.status === 404) {
          setSelectedId((cur) => (cur === id ? null : cur));
          if (selectedIdRef.current === id) {
            selectedIdRef.current = null;
          }
          setSelectedDetail(null);
          pushToast("warning", "所选文献已不存在或已被删除");
        } else {
          setSelectedDetail(null);
          pushToast("error", err instanceof Error ? err.message : "加载文献详情失败");
        }
      } finally {
        if (reqSeq === detailReqSeqRef.current) {
          setDetailLoading(false);
        }
      }
    },
    [pushToast],
  );

  const refreshSelectedDetail = useCallback(async () => {
    const curId = selectedIdRef.current;
    if (curId) {
      await loadDetail(curId);
    }
  }, [loadDetail]);

  const loadLibraryRef = useRef(loadLibrary);
  useEffect(() => {
    loadLibraryRef.current = loadLibrary;
  }, [loadLibrary]);

  const refreshSelectedDetailRef = useRef(refreshSelectedDetail);
  useEffect(() => {
    refreshSelectedDetailRef.current = refreshSelectedDetail;
  }, [refreshSelectedDetail]);

  const applyGlobalActiveTasksCount = useCallback(
    (nextCount: number, onBecameIdle?: () => void) => {
      const { nextCount: normalized, becameIdle } = computeActiveTaskTransition(
        prevActiveTasksCountRef.current,
        nextCount,
      );
      prevActiveTasksCountRef.current = normalized;
      setActiveTasksCount(normalized);

      if (becameIdle) {
        libraryNeedsRefreshOnReturnRef.current = false;
        void loadLibraryRef.current();
        void refreshSelectedDetailRef.current();
        onBecameIdle?.();
      }
    },
    [],
  );

  // Load health & system settings
  const loadSystemInfo = useCallback(async () => {
    try {
      const [h, s] = await Promise.all([systemApi.health(), systemApi.getSettings()]);
      setHealth(h);
      setSettings(s);
      applyGlobalActiveTasksCount(h.async_tasks_pending + h.async_tasks_running);
    } catch {
      // Non-fatal in status bar
    }
  }, [applyGlobalActiveTasksCount]);

  // Initial load after authentication
  useEffect(() => {
    if (!actor) return;
    void loadTaxonomy();
    void loadSystemInfo();
  }, [actor, loadTaxonomy, loadSystemInfo]);

  useEffect(() => {
    if (!actor) return;
    void loadLibrary();
  }, [actor, loadLibrary]);

  useEffect(() => {
    if (!actor) return;
    void loadDetail(selectedId);
  }, [actor, selectedId, loadDetail]);

  // Refresh library + selected detail when returning to library view after async tasks occurred
  useEffect(() => {
    viewRef.current = view;
    if (actor && view === "library" && libraryNeedsRefreshOnReturnRef.current) {
      libraryNeedsRefreshOnReturnRef.current = false;
      void loadLibraryRef.current();
      void refreshSelectedDetailRef.current();
      void loadSystemInfo();
    }
  }, [actor, view, loadSystemInfo]);

  // Periodic lightweight health/active-task poll while authenticated
  useEffect(() => {
    if (!actor) return;
    const intervalMs = activeTasksCount > 0 ? 2500 : 30000;
    const timer = window.setInterval(() => {
      void loadSystemInfo();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [actor, activeTasksCount, loadSystemInfo]);

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    setView("library");
    setOffset(0);
    setActiveSearchQuery(searchInput.trim());
  };

  const handleClearSearch = () => {
    setSearchInput("");
    setActiveSearchQuery("");
    setOffset(0);
  };

  const handleClearFilters = () => {
    setFilterCollectionId(null);
    setFilterTagId(null);
    setFilterItemType("");
    setFilterReadingStatus("");
    setFilterYear("");
    setOffset(0);
  };

  const handleSelectAll = () => {
    handleClearFilters();
    setSearchInput("");
    setActiveSearchQuery("");
  };

  const handleLogout = async () => {
    try {
      await authApi.logout();
    } catch {
      // Clear local state regardless
    }
    resetSessionState();
    pushToast("info", "已安全登出");
  };

  const handleLiteratureSaved = (saved: LiteratureResponse) => {
    setView("library");
    setSelectedId(saved.id);
    selectedIdRef.current = saved.id;
    setSelectedDetail(saved);
    void loadLibraryRef.current();
    void loadSystemInfo();
  };

  const handleTaskCreated = useCallback(
    (task: AsyncTaskResponse) => {
      libraryNeedsRefreshOnReturnRef.current = true;
      if (isTaskActiveStatus(task.status)) {
        const nextCount = Math.max(prevActiveTasksCountRef.current, 0) + 1;
        prevActiveTasksCountRef.current = nextCount;
        setActiveTasksCount(nextCount);
      } else {
        // Task finished synchronously/before response returned: refresh immediately.
        libraryNeedsRefreshOnReturnRef.current = false;
        void loadLibraryRef.current();
        void refreshSelectedDetailRef.current();
        void loadSystemInfo();
      }
      setView("tasks");
    },
    [loadSystemInfo],
  );

  const handleTasksSummaryChange = useCallback(
    (activeCount: number) => {
      applyGlobalActiveTasksCount(activeCount, () => {
        void loadSystemInfo();
      });
    },
    [applyGlobalActiveTasksCount, loadSystemInfo],
  );

  const handleSyncGlobalTasks = useCallback(() => {
    void loadSystemInfo();
  }, [loadSystemInfo]);

  // ==================== Render States ====================

  if (bootLoading) {
    return (
      <div className="tm-auth-wrap">
        <div className="tm-auth-card" style={{ textAlign: "center" }}>
          <div style={{ fontWeight: 700, fontSize: 15 }}>正在连接本地文献库后端…</div>
          <div className="tm-help" style={{ marginTop: 6 }}>
            127.0.0.1:8765
          </div>
        </div>
      </div>
    );
  }

  if (bootError || !setupStatus) {
    return (
      <div className="tm-auth-wrap">
        <div className="tm-auth-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <h1 className="tm-auth-title">无法连接本地后端服务</h1>
          <div className="tm-alert tm-alert-error">{bootError || "初始化状态获取失败"}</div>
          <div className="tm-help">
            请确认论文管理系统后端已在 <code>127.0.0.1:8765</code> 启动运行。
          </div>
          <button
            type="button"
            className="tm-btn tm-btn-primary"
            onClick={() => void checkAuthBoot()}
          >
            重新连接
          </button>
        </div>
      </div>
    );
  }

  if (!actor) {
    return (
      <>
        <AuthScreen
          setupStatus={setupStatus}
          onAuthenticated={(authed) => {
            setActor(authed);
            setSetupStatus({ initialized: true, setup_allowed: false });
            pushToast("success", `欢迎回来，${authed.display_name}`);
          }}
          onRefreshStatus={() => void checkAuthBoot()}
        />
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
      </>
    );
  }

  return (
    <div className="tm-desktop">
      {/* Top Desktop Command Bar */}
      <header className="tm-topbar">
        <div className="tm-brand">
          <div className="tm-brand-icon">
            <IconBook size={16} />
          </div>
          <span className="tm-brand-title">论文管理系统</span>
        </div>

        <nav className="tm-nav-tabs" aria-label="主功能区">
          <button
            type="button"
            className={`tm-nav-tab ${view === "library" ? "active" : ""}`}
            onClick={() => setView("library")}
          >
            <IconBook size={15} />
            文献库
          </button>
          <button
            type="button"
            className={`tm-nav-tab ${view === "tasks" ? "active" : ""}`}
            onClick={() => setView("tasks")}
          >
            <IconActivity size={15} />
            任务进度
            {activeTasksCount > 0 && <span className="tm-badge-count">{activeTasksCount}</span>}
          </button>
          <button
            type="button"
            className={`tm-nav-tab ${view === "audit" ? "active" : ""}`}
            onClick={() => setView("audit")}
          >
            <IconShield size={15} />
            审计日志
          </button>
          <button
            type="button"
            className={`tm-nav-tab ${view === "settings" ? "active" : ""}`}
            onClick={() => setView("settings")}
          >
            <IconSettings size={15} />
            系统设置
          </button>
        </nav>

        {/* Global Chinese Full-Text Search Bar */}
        <form className="tm-search-box" onSubmit={handleSearchSubmit} role="search">
          <IconSearch size={15} style={{ color: "var(--text-muted)", flexShrink: 0 }} />
          <input
            ref={searchInputRef}
            type="text"
            className="tm-search-input"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="中文全文检索（标题、摘要、正文、笔记）… Ctrl+K"
            aria-label="中文全文检索"
          />
          {(searchInput || activeSearchQuery) && (
            <button
              type="button"
              className="tm-search-clear"
              onClick={handleClearSearch}
              title="清除检索"
              aria-label="清除检索"
            >
              <IconX size={14} />
            </button>
          )}
        </form>

        {/* Quick Actions & User */}
        <div className="tm-topbar-actions">
          <button
            type="button"
            className="tm-btn tm-btn-primary tm-btn-sm"
            onClick={() => {
              setUploadModalTab("single");
              setUploadModalOpen(true);
            }}
          >
            <IconUpload size={14} />
            上传文件
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            onClick={() => {
              setUploadModalTab("bib");
              setUploadModalOpen(true);
            }}
          >
            <IconImport size={14} />
            导入题录
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            onClick={() => {
              setUploadModalTab("snapshot");
              setUploadModalOpen(true);
            }}
          >
            <IconGlobe size={14} />
            网页快照
          </button>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            onClick={() => {
              setEditingLit(null);
              setLitModalOpen(true);
            }}
          >
            <IconPlus size={14} />
            新建文献
          </button>

          <span className="tm-user-chip" title={`登录账号：${actor.username}`}>
            {actor.display_name}
          </span>
          <button
            type="button"
            className="tm-btn tm-btn-ghost tm-btn-sm"
            onClick={() => void handleLogout()}
            title="退出当前登录会话"
          >
            <IconLogOut size={14} />
            登出
          </button>
        </div>
      </header>

      {/* Main Workspace Area */}
      <main className="tm-workspace">
        {view === "library" && (
          <>
            <Sidebar
              collections={collections}
              tags={tags}
              totalCount={allCount}
              selectedCollectionId={filterCollectionId}
              selectedTagId={filterTagId}
              selectedReadingStatus={filterReadingStatus || null}
              onSelectAll={handleSelectAll}
              onSelectCollection={(id) => {
                setFilterCollectionId(id);
                setOffset(0);
              }}
              onSelectTag={(id) => {
                setFilterTagId(id);
                setOffset(0);
              }}
              onSelectReadingStatus={(st) => {
                setFilterReadingStatus(st || "");
                setOffset(0);
              }}
              onRefreshTaxonomy={async () => {
                await loadTaxonomy();
                await Promise.all([loadLibraryRef.current(), refreshSelectedDetailRef.current()]);
              }}
              onRequestDelete={setDeleteReq}
              onConflict={setConflict}
              onToast={pushToast}
            />

            <LiteratureList
              mode={activeSearchQuery.trim() ? "search" : "list"}
              loading={listLoading}
              items={items}
              searchQuery={activeSearchQuery}
              searchHits={searchHits}
              total={total}
              limit={PAGE_LIMIT}
              offset={offset}
              selectedId={selectedId}
              collections={collections}
              tags={tags}
              filterCollectionId={filterCollectionId}
              filterTagId={filterTagId}
              filterItemType={filterItemType}
              filterReadingStatus={filterReadingStatus}
              filterYear={filterYear}
              onSelect={setSelectedId}
              onChangeItemType={(v) => {
                setFilterItemType(v);
                setOffset(0);
              }}
              onChangeReadingStatus={(v) => {
                setFilterReadingStatus(v);
                setOffset(0);
              }}
              onChangeYear={(v) => {
                setFilterYear(v);
                setOffset(0);
              }}
              onClearFilters={handleClearFilters}
              onClearSearch={handleClearSearch}
              onRefresh={() => {
                void loadLibraryRef.current();
                void refreshSelectedDetailRef.current();
              }}
              onPageChange={setOffset}
            />

            <DetailInspector
              literature={selectedDetail}
              loading={detailLoading}
              collections={collections}
              tags={tags}
              onEditLiterature={(lit) => {
                setEditingLit(lit);
                setLitModalOpen(true);
              }}
              onLiteratureUpdated={(updated) => {
                setSelectedDetail(updated);
                setItems((prev) => prev.map((it) => (it.id === updated.id ? updated : it)));
                void loadLibrary();
              }}
              onLiteratureDeleted={(id) => {
                if (selectedIdRef.current === id) {
                  selectedIdRef.current = null;
                  setSelectedId(null);
                  setSelectedDetail(null);
                }
                void loadLibraryRef.current();
              }}
              onRequestDelete={setDeleteReq}
              onConflict={setConflict}
              onToast={pushToast}
            />
          </>
        )}

        {view === "tasks" && (
          <TasksView
            globalActiveTasksCount={activeTasksCount}
            onTasksSummaryChange={handleTasksSummaryChange}
            onSyncGlobalTasks={handleSyncGlobalTasks}
            onToast={pushToast}
          />
        )}

        {view === "audit" && <AuditLogsView onToast={pushToast} />}

        {view === "settings" && (
          <SettingsView
            actor={actor}
            health={health}
            settings={settings}
            onSettingsUpdated={setSettings}
            onRefreshHealth={loadSystemInfo}
            onLoggedOut={() => {
              resetSessionState();
              pushToast("info", "全部会话已注销，请重新登录");
            }}
            onTaskCreated={handleTaskCreated}
            onRequestDelete={setDeleteReq}
            onToast={pushToast}
          />
        )}
      </main>

      {/* Bottom Desktop Status Bar */}
      <footer className="tm-statusbar">
        <div className="tm-status-group">
          <span className="tm-status-item">
            <span
              className={`tm-status-dot ${
                health ? (health.status === "healthy" ? "ok" : "err") : "warn"
              }`}
            />
            {health
              ? `本地服务 ${health.bind_host}:${health.bind_port} · SQLite WAL 正常`
              : "正在检查后端状态…"}
          </span>
          {health && (
            <span className="tm-status-item">
              磁盘可用 {formatBytes(health.storage.disk_free_bytes)}
            </span>
          )}
          {settings?.strict_offline_mode && (
            <span className="tm-pill tm-pill-amber" style={{ padding: "0 6px" }}>
              严格离线模式
            </span>
          )}
        </div>

        <div className="tm-status-group">
          {activeTasksCount > 0 ? (
            <button
              type="button"
              className="tm-status-link"
              onClick={() => setView("tasks")}
            >
              {activeTasksCount} 个后台任务运行中…
            </button>
          ) : (
            <span>后台任务空闲</span>
          )}
          <span>零外联 · 离线就绪</span>
        </div>
      </footer>

      {/* Shared Modals */}
      <LiteratureFormModal
        open={litModalOpen}
        editing={editingLit}
        collections={collections}
        tags={tags}
        defaultCollectionId={filterCollectionId}
        onClose={() => {
          setLitModalOpen(false);
          setEditingLit(null);
        }}
        onSaved={handleLiteratureSaved}
        onDeleted={(id) => {
          if (selectedIdRef.current === id) {
            selectedIdRef.current = null;
            setSelectedId(null);
            setSelectedDetail(null);
          }
          void loadLibraryRef.current();
        }}
        onConflict={setConflict}
        onSelectExisting={(id) => {
          setView("library");
          setSelectedId(id);
        }}
      />

      <UploadImportModal
        open={uploadModalOpen}
        initialTab={uploadModalTab}
        collections={collections}
        tags={tags}
        defaultCollectionId={filterCollectionId}
        strictOfflineMode={Boolean(settings?.strict_offline_mode)}
        onClose={() => setUploadModalOpen(false)}
        onLiteratureAdded={handleLiteratureSaved}
        onLibraryChanged={() => {
          void loadLibraryRef.current();
          void refreshSelectedDetailRef.current();
          void loadSystemInfo();
        }}
        onTaskCreated={handleTaskCreated}
        onRequestDelete={setDeleteReq}
        onToast={pushToast}
      />

      <ConfirmDeleteModal request={deleteReq} onClose={() => setDeleteReq(null)} />
      <ConflictModal
        conflict={conflict}
        onClose={() => setConflict(null)}
        onError={(msg) => pushToast("error", msg)}
      />
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
