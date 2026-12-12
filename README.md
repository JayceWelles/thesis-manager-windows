# Thesis Manager（Windows 版论文文献管理系统）

本地优先的论文与文献管理桌面系统：FastAPI 后端 + React 前端，SQLite 本地存储，支持文献导入（PDF/DOCX/BibTeX/RIS 等）、中文全文检索、集合与标签、笔记与标注、任务队列、审计日志与备份。默认仅监听 127.0.0.1，数据不出本机。

## 结构
- `backend/`：FastAPI 后端（`app/` 源码、`alembic/` 迁移、`tests/` 测试）
- `frontend/`：React + Vite 前端
- `packaging/`：Windows 安装包与服务脚本（NSIS、PowerShell）、macOS 打包脚本
- `.env.example`：配置模板，复制为 `.env` 后按需修改，切勿提交真实密钥

## 快速开始（开发）
后端：`cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements.txt && python -m app.run`
前端：`cd frontend && npm install && npm run dev`

## 许可
MIT，见 LICENSE。示例数据中的地名、人名均为虚构示例。
