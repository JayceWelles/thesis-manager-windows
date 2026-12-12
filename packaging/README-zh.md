# 论文管理系统（Thesis Manager）Windows 正式版安装与使用说明（v1.0.0）

> **定位**：本地优先、100% 免费开源、零遥测的论文文献管理与写作系统（Phase 1 正式安装包 v1.0.0）。
> **安全红线**：严格仅绑定本机回环 `127.0.0.1:8765`，无任何默认账号与预设口令，不暴露公网，不向任何第三方发送遥测数据。

---

## 一、版本与范围说明

- **安装器版本**：`v1.0.0`（对应通过第五次独立第三方全量审计且零发现的 Phase 1 代码基线）。
- **内部 API 版本口径**：后端配置 `backend/app/core/config.py` 中的 `app_version` 字段仍保持为 `0.1.0`（打包过程严守源码零改动原则未作修改），因此在 `/api/v1/system/health` 与 `/api/v1/openapi.json` 中返回的版本号为 `0.1.0`，属预期现象。
- **Phase 1 功能范围**：完整后端 API（认证与双身份凭证、SQLite WAL 数据库、文献收集与 PDF/DOCX/图片/视频安全解析、RIS/BibTeX/EndNote/NoteExpress/CSL-JSON 题录导入、SSRF 防护网页离线快照、中文 jieba+FTS5 全文检索、分类/标签/笔记/非破坏性 PDF 标注、乐观锁 409 冲突保护、异步任务队列、脱敏审计日志、离线 OpenAPI 3.1 文档）+ 预编译 React 前端脚手架 `frontend/dist/`（完整写作工作台与可视化界面将于 Phase 2 接入）。
- **内置运行环境**：官方 Python 3.12.10 Embeddable Package（`win_amd64`）+ 全部预下载的 `win_amd64` 离线依赖轮子（`.whl`，含 `pip` 离线安装，安装全程无需联网）。

---

## 二、安装步骤

1. **系统要求**：Windows 10 / Windows 11 64 位（推荐 Win11 专业版 23H2 及以上）。
2. 双击运行安装程序：`论文管理系统-v1.0.0-win64-安装程序.exe`（需 UAC 管理员确认）。
3. **选择组件**：
   - `主程序与 Python 3.12 离线运行环境`（必选）：部署后端源码、前端静态资源、Python 3.12.10 Embeddable 及离线安装全部依赖轮子。
   - `创建桌面与开始菜单快捷方式`（默认勾选）。
   - `注册为 Windows 服务（开机自启）`（**默认不勾选**，可选）：使用免费开源的 WinSW（MIT 协议）将后端注册为 Windows 系统服务 `ThesisManager`，适合需要开机自启或锁屏后仍通过 Tailscale 远程维护的场景。
4. **选择程序安装目录**：默认 `C:\Program Files\ThesisManager`（可自定义，支持中文路径）。
5. **选择论文数据目录（物理分离）**：默认 `%LOCALAPPDATA%\ThesisManager\data`（例如 `C:\Users\<您的用户名>\AppData\Local\ThesisManager\data`）。
   - 安装程序禁止将数据目录放在程序安装目录内部，确保程序升级与卸载绝不误删论文数据。
   - 安装程序会自动通过 `icacls` 加固数据目录 NTFS 权限（仅当前用户、`SYSTEM` 与 `Administrators` 可读写）。
6. 等待安装程序自动完成离线依赖轮子安装（约 15–30 秒，无需联网）及运行环境自检，完成后点击“完成”。

> **静默安装参数（用于自动化或沙盒验收）**：
> ```cmd
> 论文管理系统-v1.0.0-win64-安装程序.exe /S /DATADIR=D:\Sandbox\ThesisData /D=D:\Sandbox\ThesisManager
> ```
> 注：NSIS 规范要求 `/D=...` 必须位于命令行最后且不加引号；静默安装默认不注册 Windows 服务。

---

## 三、启动与停止方法

### 1. 手动启停（默认模式）
- **启动**：双击桌面或开始菜单中的 **“启动论文管理系统”**（对应安装目录 `启动论文管理系统.bat`）。
  - 自动启动内置 Python 运行 `python.exe -m app.run`（完整沿用后端 `127.0.0.1` 回环绑定校验与端口冲突检测）。
  - 启动就绪后自动在默认浏览器打开 `http://127.0.0.1:8765`。
- **停止**：双击桌面或开始菜单中的 **“停止论文管理系统”**（对应安装目录 `停止论文管理系统.bat`）。

### 2. Windows 服务模式（可选）
若安装时勾选了“注册为 Windows 服务”，或安装后希望启用开机自启：
- 启用服务：右键“以管理员身份运行”安装目录下的 `scripts\install-service.bat`。
- 移除服务：右键“以管理员身份运行”安装目录下的 `scripts\uninstall-service.bat`。
- 服务名称：`ThesisManager`，日志位于 `<安装目录>\logs\service\`。

### 3. 端口与冲突排查
- 默认监听地址：**`127.0.0.1:8765`**（前后端同端口单进程托管，严禁绑定 `0.0.0.0`）。
- 如启动提示端口 `8765` 已被占用，请用记事本打开 `<安装目录>\.env`（保持 UTF-8 编码保存），修改：
  ```ini
  THESIS_PORT=8766
  THESIS_ALLOWED_ORIGINS=http://127.0.0.1:8766,http://localhost:8766
  ```
  保存后重新启动即可。

---

## 四、首次运行与创建管理员账号（无默认密码）

本系统遵循零信任安全设计：**无任何默认用户名或预设密码**。首次启动后，必须从**本机 `127.0.0.1` 直连**（禁止经过任何反向代理头）执行 `/api/v1/auth/setup` 现场创建唯一管理员账号。

### 方式 A：使用内置交互式向导（推荐）
1. 先运行 **“启动论文管理系统”**。
2. 双击开始菜单或安装目录中的 **“初始化管理员向导”**（`初始化管理员向导.bat`）。
3. 按屏幕提示输入：
   - 管理员用户名（2–64 位，允许字母、数字、`_`、`.`、`-`）
   - 显示名称（如作者姓名）
   - 高强度密码（12–128 位，且至少包含大写字母、小写字母、数字、特殊字符中的 3 类；输入过程掩码隐藏并需二次确认）
4. 创建成功后，可登录并访问离线 API 文档：`http://127.0.0.1:8765/api/v1/docs`。

### 方式 B：通过本机 PowerShell 直接调用 `/api/v1/auth/setup`
```powershell
$body = @{
    username     = "<主账号用户名>"
    display_name = "<显示名称>"
    password     = "<现场设置的高强度密码，>=12位含3类字符>"
} | ConvertTo-Json

Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/v1/auth/setup" `
    -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Headers @{ Origin = "http://127.0.0.1:8765" } `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($body))
```

### 创建远程代操作服务凭证（Scoped API Token）
主账号登录后，可通过 `POST /api/v1/auth/tokens` 签发可随时一键吊销的 `agent` Scoped API Token（明文仅在创建响应中返回一次，数据库仅存储 SHA-256 哈希）。

---

## 五、Tailscale Serve 远程安全访问说明

严禁将本服务暴露至公网，严禁绑定 `0.0.0.0`，严禁使用明文 `http://<Tailscale-IP>` 远程访问。远程访问请通过本机已登录的 **Tailscale** 内置 `tailscale serve` 提供仅限 Tailnet 内部可见的自动 HTTPS 反向代理：

### 1. 修改 `<安装目录>\.env`
在 `THESIS_ALLOWED_ORIGINS` 中追加您的 Tailscale MagicDNS HTTPS 域名，并开启本机受信任反代头解析（仅信任回环反代的最右侧合法跳）：
```ini
THESIS_HOST=127.0.0.1
THESIS_PORT=8765
THESIS_ALLOWED_ORIGINS=http://127.0.0.1:8765,http://localhost:8765,https://<your-host>.<your-tailnet>.ts.net
THESIS_TRUST_PROXY_HEADERS=true
```
修改后请重启论文管理系统服务（确保**首次管理员初始化**已在本机直连完成后再开启远程代理）。

### 2. 在 Win11 终端发布 HTTPS 代理（仅限 Tailnet）
```powershell
# 查看当前 Tailnet 域名
tailscale status

# 将本机 127.0.0.1:8765 发布为 Tailnet 内部 HTTPS（默认 443 端口，后台持久化）
tailscale serve --bg http://127.0.0.1:8765

# 查看当前发布状态
tailscale serve status

# 如需关闭远程发布
tailscale serve --https=443 off
```

### 3. 收紧 Tailscale ACLs 与电源策略
- **ACL 最小权限**：在 Tailscale 管理控制台的 ACLs 中收紧规则，仅允许指定授权节点访问本机 HTTPS 端口，拒绝 Tailnet 内其他设备访问。
- **电源策略建议**：如需锁屏或无人值守时保持远程可用，建议安装为 Windows 服务，并在“Windows 设置 → 系统 → 电源和电池”中将**“接通电源时，在此时间后使设备进入睡眠状态”设为“从不”**（可仅设置自动关闭显示器）。

---

## 六、LibreOffice 检测与安装指引

为避免基础安装包体积膨胀（便携版 LibreOffice 约 400–600MB），本安装程序**不捆绑** LibreOffice，而是采用“检测 + 免费开源安装指引”策略，供后续 Word (`.docx`) 模板导出统一转 PDF 流水线调用：

1. 双击开始菜单或安装目录中的 **“检测LibreOffice”**（`检测LibreOffice.bat`），查看本机是否已安装 `soffice.exe`。
2. 若未安装，任选以下一种免费开源方式安装：
   - **方式 1（推荐，Win11 自带 winget）**：在 PowerShell 执行：
     ```powershell
     winget install --id TheDocumentFoundation.LibreOffice -e
     ```
   - **方式 2（官网安装）**：前往 [https://www.libreoffice.org/download/download-libreoffice/](https://www.libreoffice.org/download/download-libreoffice/) 下载 Windows 64 位 `.msi` 安装包并默认安装。

---

## 七、数据目录位置、安全加固与迁移方法

### 1. 默认目录结构（物理分离）
默认位于 `%LOCALAPPDATA%\ThesisManager\data`（或在安装向导中指定的路径）：
```text
<DATA_DIR>\
  thesis_manager.db          # SQLite WAL 主数据库（含 FTS5 索引）
  thesis_manager.db-wal      # SQLite WAL 日志文件
  thesis_manager.db-shm      # SQLite 共享内存索引
  blobs\                     # UUID 分片存储的文献与素材原始文件
  config\secret.key          # 首次启动自动生成的高熵签名密钥
  logs\                      # 脱敏审计日志（audit.jsonl）与运行日志
  backups\                   # 一致性热备快照目录
  tmp\                       # 临时缓存与 PID 文件
```

> **全盘加密建议**：因论文文献与调研资料可能包含敏感内容，强烈建议在 Windows 11 专业版中为系统盘与数据盘开启 **BitLocker 设备加密**。

### 2. 数据目录迁移步骤
1. 先彻底停止服务（双击“停止论文管理系统”或停止 Windows 服务 `ThesisManager`）。
2. 将原 `<旧数据目录>`（含 `thesis_manager.db`、`blobs\`、`config\`、`logs\` 等全部内容）完整复制到目标磁盘的新目录（例如 `D:\ThesisData`，**不要**放在系统目录或程序安装目录内）。
3. 核对新目录文件数量与大小无误后，为新目录加固 NTFS 权限（建议仅当前用户与 `SYSTEM`/`Administrators` 可读写）。
4. 用 UTF-8 编码编辑 `<安装目录>\.env`，将 `THESIS_DATA_DIR=` 更新为新路径（例如 `THESIS_DATA_DIR=D:\ThesisData`）。
5. 重新启动论文管理系统，登录并核验文献列表与 `/api/v1/system/health` 状态为 `healthy`；确认一切正常后再归档或清理旧目录。

---

## 八、数据备份与恢复

**严禁在服务运行时直接复制 `thesis_manager.db` 文件**（WAL 模式下直接文件拷贝可能导致数据库损坏或事务丢失）。

### 1. 一致性热备（推荐）
在 PowerShell 运行内置热备脚本（基于 SQLite Online Backup API，服务运行期间也可安全执行）：
```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\Program Files\ThesisManager\scripts\backup-db.ps1"
```
脚本会在 `<DATA_DIR>\backups\` 生成带时间戳的 `thesis_manager_YYYYMMDD_HHMMSS.db` 并自动执行 `PRAGMA integrity_check` 与 SHA-256 校验。完整容灾请同时备份 `<DATA_DIR>\blobs\` 与 `<DATA_DIR>\config\` 目录至移动硬盘或加密存储。

### 2. 数据库恢复
1. 停止论文管理系统服务。
2. 先将当前 `<DATA_DIR>` 整体复制一份作为“恢复前保护快照”。
3. 用校验通过的备份 `.db` 替换 `<DATA_DIR>\thesis_manager.db`（同时删除旧的 `.db-wal` 与 `.db-shm` 文件），并核对 `blobs\` 与 `config\` 目录完整。
4. 重新启动服务并检查健康状态。

---

## 九、覆盖升级流程（面向后续版本）

本次 `v1.0.0` 为全新正式安装版；后续发布新版本（如 `v1.0.1` / `v2.0.0`）时，请严格按以下标准流程升级：

1. **停止旧服务**：运行“停止论文管理系统”，若已注册 Windows 服务请执行 `scripts\uninstall-service.bat` 或 `net stop ThesisManager`。
2. **备份数据库与配置**：运行 `scripts\backup-db.ps1` 生成一致性数据库快照，并备份 `<安装目录>\.env`（安装程序默认也会保留已有 `.env`）及 `<DATA_DIR>\blobs\`。
3. **替换程序文件**：运行新版本安装程序安装至原目录（数据目录物理分离，不会受影响）。
4. **执行 Alembic 数据库结构迁移**：
   在安装目录的 `backend` 子目录下执行：
   ```cmd
   cd /d "C:\Program Files\ThesisManager\backend"
   set PYTHONUTF8=1
   set PYTHONNOUSERSITE=1
   ..\python\python.exe -m alembic upgrade head
   ```
   （注：后端启动时 `DatabaseManager.init_schema()` 也会幂等执行 `alembic upgrade head`，但升级前显式执行并确认返回码为 0 可提前发现结构问题。）
5. **启动新服务并验证**：运行“启动论文管理系统”（或重新注册并启动 Windows 服务），确认访问 `http://127.0.0.1:8765` 与 `/api/v1/system/health` 返回 `healthy` 且原有文献完整可用。

---

## 十、卸载说明

1. 通过 Windows“设置 → 应用 → 已安装的应用”、开始菜单“卸载论文管理系统”或直接双击 `<安装目录>\Uninstall.exe` 启动卸载向导。
2. 卸载程序会自动停止运行中的后端进程与 Windows 服务，并清理程序文件、内置 Python 环境、离线轮子与快捷方式。
3. **数据默认永久保留**：卸载页面中的 **“同时删除论文数据目录”** 复选框**默认不勾选**。即使手动勾选，仍必须连续通过**两次默认选择“否”的强警告确认框**才会删除数据目录；静默卸载（`/S`）绝不删除任何数据。

---

## 十一、常见问题排查

- **离线依赖意外损坏**：运行 `<安装目录>\scripts\repair-deps.bat` 可利用随包附带的 `wheels\` 目录重新离线修复全部依赖。
- **启动后浏览器提示无法访问**：请查看 `<DATA_DIR>\logs\server-stderr.log` 与 `server-stdout.log` 定位原因（常见为端口冲突或 `.env` 配置了非法 `THESIS_HOST`）。
- **开源许可**：本软件及全部内置依赖（Python、FastAPI、Uvicorn、SQLAlchemy、Alembic、jieba、pypdf、pdfplumber、pypdfium2、python-docx、Pillow、httpx、nh3、argon2-cffi、React、WinSW 等）均为免费开源软件（MIT / BSD / Apache-2.0 / PSF），零商业闭源组件。
