"""FastAPI application factory with security headers, offline OpenAPI docs, and SPA hosting."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.router import api_v1_router
from app.core.audit import AuditService
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager
from app.core.deps import ActorContext, require_scope
from app.core.exceptions import NotFoundError, SecurityError, register_exception_handlers
from app.services.storage import safe_resolve_under
from app.services.tasks import TaskManager

import jieba

logger = logging.getLogger("thesis_manager.main")

OFFLINE_DOCS_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Thesis Manager OpenAPI 3.1 文档（离线版）</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --fg: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; --border: #334155; }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); line-height: 1.5; }
    header { padding: 1.25rem 2rem; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
    main { max-width: 1100px; margin: 1.5rem auto; padding: 0 1.5rem 3rem; }
    .ep { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 0.9rem 1.1rem; margin-bottom: 0.75rem; }
    .method { display: inline-block; min-width: 68px; text-align: center; font-weight: 700; font-size: 0.78rem; padding: 2px 8px; border-radius: 4px; margin-right: 0.75rem; text-transform: uppercase; }
    .get { background: #0369a1; } .post { background: #15803d; } .patch { background: #b45309; } .delete { background: #b91c1c; }
    .path { font-family: ui-monospace, monospace; font-size: 0.95rem; }
    .summary { color: var(--muted); font-size: 0.88rem; margin-top: 0.35rem; }
    a { color: var(--accent); text-decoration: none; }
  </style>
</head>
<body>
  <header>
    <div><strong>Thesis Manager API 文档</strong> <span style="color:var(--muted)">(OpenAPI 3.1 · 100% 离线零外联)</span></div>
    <a href="/api/v1/openapi.json">下载 openapi.json</a>
  </header>
  <main id="root">正在加载接口契约...</main>
  <script>
    fetch('/api/v1/openapi.json', { credentials: 'same-origin' })
      .then(r => r.json())
      .then(spec => {
        const root = document.getElementById('root');
        root.innerHTML = '';
        const h = document.createElement('p');
        h.style.color = '#94a3b8';
        h.textContent = `${spec.info.title} v${spec.info.version} — 共 ${Object.keys(spec.paths || {}).length} 个路径`;
        root.appendChild(h);
        for (const [path, ops] of Object.entries(spec.paths || {})) {
          for (const [method, meta] of Object.entries(ops)) {
            const div = document.createElement('div');
            div.className = 'ep';
            const badge = document.createElement('span');
            badge.className = 'method ' + method.toLowerCase();
            badge.textContent = method.toUpperCase();
            const p = document.createElement('span');
            p.className = 'path';
            p.textContent = path;
            const s = document.createElement('div');
            s.className = 'summary';
            s.textContent = (meta.summary || meta.operationId || '') + (meta.tags ? ` [${meta.tags.join(', ')}]` : '');
            div.appendChild(badge);
            div.appendChild(p);
            div.appendChild(s);
            root.appendChild(div);
          }
        }
      })
      .catch(err => { document.getElementById('root').textContent = '加载失败：' + err; });
  </script>
</body>
</html>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_directories()
    cfg.get_or_create_secret_key()
    jieba.dt.tmp_dir = str(cfg.tmp_dir)

    dbm = DatabaseManager(cfg)
    dbm.init_schema()
    audit = AuditService(cfg.logs_dir)
    task_manager = TaskManager(dbm, max_workers=cfg.task_workers)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        app.state.task_manager.shutdown()
        app.state.audit.close()
        app.state.db.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="本地优先、全开源、零遥测的论文文献管理与写作系统后端 API（Phase 1）",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = dbm
    app.state.audit = audit
    app.state.task_manager = task_manager
    app.state.web_snapshot_transport = None

    register_exception_handlers(app)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=cfg.trusted_hosts_list,
        www_redirect=False,
    )

    if cfg.env == "development":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.allowed_origins_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token", "Authorization", "If-Match"],
        )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.include_router(api_v1_router)

    @app.get("/api/v1/openapi.json", include_in_schema=False)
    def get_openapi_schema(_actor: ActorContext = Depends(require_scope("read"))):
        return JSONResponse(content=app.openapi())

    @app.get("/api/v1/docs", include_in_schema=False)
    def get_offline_docs(_actor: ActorContext = Depends(require_scope("read"))):
        return HTMLResponse(
            content=OFFLINE_DOCS_HTML,
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'",
            },
        )

    # Production single-port SPA hosting (serves frontend/dist when built)
    dist_dir = Path(cfg.frontend_dist_dir)
    if (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="spa-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                raise NotFoundError("接口路径", f"/{full_path}")
            if full_path:
                try:
                    candidate = safe_resolve_under(dist_dir, dist_dir / full_path)
                    if candidate.is_file():
                        return FileResponse(str(candidate))
                except (SecurityError, OSError) as exc:
                    logger.debug("Static asset lookup fallback for %s: %s", full_path, exc)
            return FileResponse(str(dist_dir / "index.html"))

    return app


def __getattr__(name: str):
    """Lazily build default app for `uvicorn app.main:app` without side effects on test import."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
