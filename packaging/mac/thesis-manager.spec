# -*- mode: python ; coding: utf-8 -*-
# 论文管理系统 v1.0.0 — PyInstaller 构建配置（macOS）
#
# 仅在他 Mac 上由 packaging/mac/build_mac.sh 调用，构建机 不跑这个文件。
# 入口：backend/app/run.py（内含端口占用检查 + uvicorn 启动）。
#
# 注意点：
# - datas 必须包含 frontend/dist（SPA 静态文件）和 backend/alembic（迁移脚本目录）。
#   database.init_schema() 用 BACKEND_DIR / "alembic" 打开真实迁移目录，
#   所以 alembic 必须作为真实文件打包，不能只进 PYZ 归档。
# - runtime hook（pyinstaller_runtime_hook.py）负责：
#   数据目录 -> ~/Library/Application Support/ThesisManager
#   前端目录 -> 包内 frontend/dist
#   日志重定向到数据目录 logs/，首次启动自动打开浏览器。
# - hiddenimports 覆盖 uvicorn / alembic / sqlalchemy 在运行时动态 import 的模块。
# - 构建后必须跑冒烟测试（build_mac.sh 会做）：启动 .app，/api/v1/health 返回
#   healthy 才算成功；失败则降级为便携文件夹方案。

import os

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))

block_cipher = None

a = Analysis(
    [os.path.join(ROOT, "backend", "app", "run.py")],
    pathex=[os.path.join(ROOT, "backend")],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "frontend", "dist"), "frontend/dist"),
        (os.path.join(ROOT, "backend", "alembic"), "alembic"),
        (os.path.join(ROOT, ".env.example"), "."),
    ],
    hiddenimports=[
        "uvicorn.loops.asyncio",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.http.httptools_impl",
        "uvicorn.protocols.websockets.websockets_impl",
        "uvicorn.protocols.websockets.wsproto_impl",
        "uvicorn.lifespan.on",
        "uvicorn.lifespan.off",
        "alembic",
        "alembic.config",
        "alembic.script",
        "alembic.runtime.migration",
        "alembic.runtime.environment",
        "sqlalchemy",
        "sqlalchemy.sql.default_comparator",
        "sqlalchemy.dialects.sqlite",
        "pydantic",
        "pydantic.deprecated",
        "multipart",
        "jieba",
        "PIL",
        "pypdf",
        "pdfplumber",
        "pypdfium2",
        "docx",
        "defusedxml",
        "httpx",
        "bs4",
        "nh3",
        "argon2",
        "argon2.low_level",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[os.path.join(ROOT, "packaging", "mac", "pyinstaller_runtime_hook.py")],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ThesisManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # 无窗口应用：不弹终端，日志写进数据目录 logs/
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,  # 按构建机原生架构（arm64 / x86_64 自动）
    codesign_identity=None,  # 未签名：首次打开需右键 -> 打开
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ThesisManager",
)

app = BUNDLE(
    coll,
    name="ThesisManager.app",
    icon=None,
    bundle_identifier="com.thesis.manager",
    info_plist={
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "NSHumanReadableCopyright": "Thesis Manager 1.0.0",
        "NSHighResolutionCapable": True,
    },
)
