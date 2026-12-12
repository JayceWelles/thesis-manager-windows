# 论文管理系统 v1.0.0 — Mac 安装说明

在你的 Mac 上照着做，三步，不用装 Tailscale，不用开远程登录。

## 准备：装 Python 3.12

Mac 自带的 Python 是 3.9，不能用。装一个 3.12：

1. 打开 https://www.python.org/downloads/macos/
2. 下载 macOS 64-bit universal2 installer（3.12.x），双击安装，一路点“继续”。

装好后打开“终端”，输入 `python3.12 --version`，能显示 3.12.x 就行。

## 第一步：解压源码包

把 `thesis-manager-mac-source.zip` 解压到任意位置（比如桌面），得到 `thesis-manager` 文件夹。

## 第二步：跑一条构建命令

在终端里进到这个文件夹，跑：

```bash
cd ~/Desktop/thesis-manager
bash packaging/mac/build_mac.sh
```

这条命令会自己做完：建虚拟环境、装依赖、跑测试、打包。需要联网（下载依赖包），大概几分钟。跑完最后几行会告诉你产出了什么。

- 成功时产出：`dist-mac/ThesisManager.app`（可能还有 `.dmg`）
- 一定有：`dist-mac/ThesisManager-portable/`（便携文件夹）

## 第三步：打开使用

- 有 `.app`：把它拖到 `/Applications`，双击打开。浏览器自动打开 http://127.0.0.1:8765 。
- 只有便携文件夹：打开它，双击 `启动论文管理系统.command`，浏览器自动打开。

首次使用按网页向导设置管理员密码（没有默认密码，自己设一个高强度密码）。

## 数据存在哪

`~/Library/Application Support/ThesisManager/`（数据库、文献、附件都在这）。删 App 不会删数据；想彻底卸载时手动删这个文件夹。

## 常见问题

- **双击 .app 提示“无法打开，因为无法验证开发者”**：右键点击 .app → 选择“打开” → 再点“打开”。只用操作一次。
- **双击 .command 提示未知来源**：去“系统设置 → 隐私与安全性”，找到提示点“仍要打开”。
- **弹窗问“是否允许 Python 接受传入连接”**：点“允许”。服务只监听本机 127.0.0.1，不暴露到外网。
- **提示端口 8765 被占用**：先关掉已在跑的旧服务，或在终端里用 `THESIS_PORT=8766 bash packaging/mac/build_mac.sh` 换端口（只影响本次构建测试；日常使用改便携文件夹里的 `.env`）。
- **想开机自启**：见 `packaging/mac/com.thesis-manager.plist` 里面的注释（可选）。
- **建议开 FileVault**：系统设置 → 隐私与安全性 → FileVault → 打开（全盘加密，保护论文数据）。

## 版本

v1.0.0（与 Windows 正式版同版；Phase 1 已通过 Carbon High 全量重审，零发现）。
