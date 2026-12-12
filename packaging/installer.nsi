; Thesis Manager (论文管理系统) Windows Installer v1.0.0
; Built with NSIS 3.09 (Unicode) on Linux using ASCII staging + File /oname for Chinese filenames.
; IMPORTANT: Invoke makensis with -INPUTCHARSET UTF8 and pure ASCII -DSTAGING_DIR and -DOUTPUT_EXE.

Unicode True

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "nsDialogs.nsh"
!include "FileFunc.nsh"
!include "Sections.nsh"

!ifndef PRODUCT_VERSION
  !define PRODUCT_VERSION "1.0.0"
!endif
!ifndef STAGING_DIR
  !error "STAGING_DIR must be defined via -DSTAGING_DIR=..."
!endif
!ifndef OUTPUT_EXE
  !error "OUTPUT_EXE must be defined via -DOUTPUT_EXE=..."
!endif

!define PRODUCT_NAME "论文管理系统 (Thesis Manager)"
!define PRODUCT_SHORT_NAME "论文管理系统"
!define PRODUCT_PUBLISHER "Thesis Manager Open Source Project"
!define PRODUCT_UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ThesisManager"
!define PRODUCT_SERVICE_ID "ThesisManager"

Name "${PRODUCT_NAME} v${PRODUCT_VERSION}"
OutFile "${OUTPUT_EXE}"
InstallDir "$PROGRAMFILES64\ThesisManager"
InstallDirRegKey HKLM "${PRODUCT_UNINST_KEY}" "InstallLocation"
RequestExecutionLevel admin
ShowInstDetails show
ShowUnInstDetails show

; LZMA solid compression for compact offline installer
SetCompressor /SOLID lzma

; Version metadata on installer executable
VIProductVersion "1.0.0.0"
VIAddVersionKey /LANG=2052 "ProductName" "论文管理系统 (Thesis Manager)"
VIAddVersionKey /LANG=2052 "FileDescription" "论文管理系统 Windows 正式版安装程序 (v1.0.0)"
VIAddVersionKey /LANG=2052 "FileVersion" "1.0.0.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "1.0.0"
VIAddVersionKey /LANG=2052 "CompanyName" "${PRODUCT_PUBLISHER}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Open Source (MIT / BSD / Apache-2.0 / PSF)"

; Modern UI configuration
!define MUI_ABORTWARNING
!define MUI_UNABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "欢迎安装 ${PRODUCT_NAME} v${PRODUCT_VERSION}"
!define MUI_WELCOMEPAGE_TEXT "本安装程序将在您的 Windows 电脑上离线部署论文管理系统（Phase 1 正式版 v1.0.0）。$\r$\n$\r$\n核心特性：$\r$\n• 100% 本地优先、免费开源、零遥测、无默认弱口令$\r$\n• 内置官方 Python 3.12.10 Embeddable 与全部离线依赖轮子（安装无需联网）$\r$\n• 严格仅绑定本机 127.0.0.1:8765，支持 Tailscale serve 安全远程访问$\r$\n• 程序目录与论文数据目录物理分离，卸载默认不删除您的数据$\r$\n$\r$\n点击“下一步”继续。"

!define MUI_FINISHPAGE_TITLE "安装已完成"
!define MUI_FINISHPAGE_TEXT "${PRODUCT_NAME} v${PRODUCT_VERSION} 已成功安装！$\r$\n$\r$\n重要安全提示：$\r$\n1. 系统无默认账号与口令。首次启动后，请运行“初始化管理员向导”在本机现场创建管理员账号。$\r$\n2. 您的数据目录已与程序目录物理分离，默认位于：$DataDir$\r$\n3. 详细说明（含 Tailscale 远程访问、LibreOffice 安装与备份升级）请参阅安装目录中的 README.md 或 使用说明.txt。"
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\使用说明.txt"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "打开中文使用说明（使用说明.txt）"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

; Variables
Var DataDir
Var DataDirDialog
Var DataDirInput
Var DataDirBrowseBtn
Var DataDirLabel

Var UnDataDialog
Var UnDeleteCheckbox
Var DeleteUserData
Var UnDataDir

; Installer Pages
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
Page custom DataDirPage DataDirPageLeave
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

; Uninstaller Pages
UninstPage custom un.DataOptionPage un.DataOptionPageLeave
!insertmacro MUI_UNPAGE_INSTFILES

; Language (Simplified Chinese)
!insertmacro MUI_LANGUAGE "SimpChinese"

; Helper macro to configure UTF-8 / isolated Python environment for child processes
!macro SetPythonEnv
  System::Call 'Kernel32::SetEnvironmentVariable(t "PYTHONUTF8", t "1")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "PYTHONIOENCODING", t "utf-8:replace")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "PYTHONNOUSERSITE", t "1")'
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "本安装程序仅支持 64 位 Windows（win_amd64 / x64）。"
    Abort
  ${EndIf}

  SetRegView 64
  SetShellVarContext current

  ; Default separated data directory: %LOCALAPPDATA%\ThesisManager\data
  StrCpy $DataDir "$LOCALAPPDATA\ThesisManager\data"

  ; Support optional /DATADIR=... command-line override (useful for automated/sandbox installs)
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/DATADIR=" $R1
  ${IfNot} ${Errors}
    ${If} $R1 != ""
      StrCpy $DataDir $R1
    ${EndIf}
  ${EndIf}
  Call TrimDataDirSlash
FunctionEnd

Function TrimDataDirSlash
  _trim_loop:
  StrLen $0 "$DataDir"
  ${If} $0 > 3
    StrCpy $1 "$DataDir" 1 -1
    ${If} $1 == "\"
      IntOp $0 $0 - 1
      StrCpy $DataDir "$DataDir" $0
      Goto _trim_loop
    ${EndIf}
  ${EndIf}
FunctionEnd

Function DataDirPage
  !insertmacro MUI_HEADER_TEXT "选择论文数据存储目录" "程序文件与论文数据物理分离，确保升级与卸载过程绝不误删论文资产。"

  nsDialogs::Create 1018
  Pop $DataDirDialog
  ${If} $DataDirDialog == error
    Abort
  ${EndIf}

  ${NSD_CreateLabel} 0 0 100% 36u "请选择用于存放 SQLite 数据库、文献原件（blobs）、密钥配置与审计日志的独立数据目录。$\r$\n此目录与程序安装目录物理分离；卸载程序默认不会删除该目录。"
  Pop $DataDirLabel

  ${NSD_CreateLabel} 0 42u 100% 12u "论文数据目录（THESIS_DATA_DIR）："
  Pop $0

  ${NSD_CreateDirRequest} 0 56u 240u 13u "$DataDir"
  Pop $DataDirInput

  ${NSD_CreateBrowseButton} 244u 55u 52u 15u "浏览(&B)..."
  Pop $DataDirBrowseBtn
  ${NSD_OnClick} $DataDirBrowseBtn OnDataDirBrowse

  ${NSD_CreateLabel} 0 80u 100% 42u "安全提示：$\r$\n• 安装程序将自动为此目录设置受限 NTFS 访问权限（仅当前用户与系统管理员可读写）。$\r$\n• 请勿将数据目录设置在程序安装目录（$INSTDIR）内部。$\r$\n• 后续如需迁移数据目录，请参考 README.md 中的迁移步骤。"
  Pop $0

  nsDialogs::Show
FunctionEnd

Function OnDataDirBrowse
  ${NSD_GetText} $DataDirInput $0
  nsDialogs::SelectFolderDialog "选择论文数据目录（与程序目录物理分离）" "$0"
  Pop $1
  ${If} $1 != "error"
    ${NSD_SetText} $DataDirInput "$1"
  ${EndIf}
FunctionEnd

Function DataDirPageLeave
  ${NSD_GetText} $DataDirInput $DataDir
  Call TrimDataDirSlash
  ${If} $DataDir == ""
    MessageBox MB_OK|MB_ICONEXCLAMATION "数据目录不能为空，请指定有效路径。"
    Abort
  ${EndIf}

  ; Reject placing DataDir equal to or inside INSTDIR
  StrLen $0 "$INSTDIR"
  StrCpy $1 "$DataDir" $0
  ${If} $1 == "$INSTDIR"
    StrCpy $2 "$DataDir" 1 $0
    ${If} $2 == ""
    ${OrIf} $2 == "\"
      MessageBox MB_OK|MB_ICONEXCLAMATION "为确保程序文件与论文数据物理分离，数据目录不能位于程序安装目录（$INSTDIR）内部！$\r$\n请改选其他目录（例如 $LOCALAPPDATA\ThesisManager\data）。"
      Abort
    ${EndIf}
  ${EndIf}
FunctionEnd

Section "!主程序与 Python 3.12 离线运行环境（必选）" SecCore
  SectionIn RO

  SetShellVarContext current
  SetRegView 64

  ; If reinstalling over an existing instance, stop any running service / backend first
  ${If} ${FileExists} "$INSTDIR\service\ThesisManagerService.exe"
    DetailPrint "正在检查并停止已存在的 ThesisManager 服务..."
    nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" stop'
    Pop $0
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\scripts\stop-server.ps1"
    DetailPrint "正在检查并停止运行中的后端进程..."
    nsExec::ExecToLog 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\stop-server.ps1" -Silent'
    Pop $0
  ${EndIf}

  ; Extract root files (ASCII sources, restore Chinese filenames via /oname)
  SetOutPath "$INSTDIR"
  File "${STAGING_DIR}/.env.example"
  File "${STAGING_DIR}/README.md"
  File "/oname=使用说明.txt" "${STAGING_DIR}/docs/README-zh.txt"
  File "/oname=启动论文管理系统.bat" "${STAGING_DIR}/launchers/start-server.bat"
  File "/oname=停止论文管理系统.bat" "${STAGING_DIR}/launchers/stop-server.bat"
  File "/oname=初始化管理员向导.bat" "${STAGING_DIR}/launchers/init-admin.bat"
  File "/oname=检测LibreOffice.bat" "${STAGING_DIR}/launchers/check-libreoffice.bat"

  ; Extract pure-ASCII subdirectories cleanly
  DetailPrint "正在释放后端源码与数据库迁移脚本..."
  SetOutPath "$INSTDIR\backend"
  File /r "${STAGING_DIR}/backend/*"

  DetailPrint "正在释放前端生产构建产物 (frontend/dist)..."
  SetOutPath "$INSTDIR\frontend"
  File /r "${STAGING_DIR}/frontend/*"

  DetailPrint "正在释放官方 Python 3.12.10 Embeddable 运行环境..."
  SetOutPath "$INSTDIR\python"
  File /r "${STAGING_DIR}/python/*"

  DetailPrint "正在释放 win_amd64 离线依赖轮子..."
  SetOutPath "$INSTDIR\wheels"
  File /r "${STAGING_DIR}/wheels/*"

  DetailPrint "正在释放启停、备份与维护脚本..."
  SetOutPath "$INSTDIR\scripts"
  File /r "${STAGING_DIR}/scripts/*"

  DetailPrint "正在释放 Windows 服务托管组件 (WinSW)..."
  SetOutPath "$INSTDIR\service"
  File /r "${STAGING_DIR}/service/*"

  ; Configure UTF-8 environment for embedded Python
  !insertmacro SetPythonEnv
  System::Call 'Kernel32::SetEnvironmentVariable(t "TM_INSTALL_DIR", t "$INSTDIR")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "TM_DATA_DIR", t "$DataDir")'

  ; Generate UTF-8 (no BOM) .env and create separated data directory layout
  DetailPrint "正在初始化物理分离数据目录与 UTF-8 配置文件 (.env)..."
  nsExec::ExecToLog '"$INSTDIR\python\python.exe" "$INSTDIR\scripts\write_env.py"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "初始化数据目录或生成 .env 配置文件失败（退出码：$0）。"
    Abort
  ${EndIf}

  ; Harden NTFS ACLs on separated data directory (best-effort, locale-independent SIDs)
  DetailPrint "正在加固数据目录 NTFS 访问权限..."
  ReadEnvStr $R2 "USERDOMAIN"
  ReadEnvStr $R3 "USERNAME"
  ${If} $R3 != ""
    ${If} $R2 != ""
      nsExec::ExecToLog 'icacls "$DataDir" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$R2\$R3:(OI)(CI)F"'
    ${Else}
      nsExec::ExecToLog 'icacls "$DataDir" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$R3:(OI)(CI)F"'
    ${EndIf}
    Pop $0
  ${EndIf}

  ; Install all Python binary wheels 100% offline using bundled pip
  DetailPrint "正在离线安装全部 Python 生产依赖轮子（无需联网，请稍候约 15-30 秒）..."
  nsExec::ExecToLog '"$INSTDIR\python\python.exe" -m pip install --isolated --no-index --find-links "$INSTDIR\wheels" --no-cache-dir --disable-pip-version-check --no-warn-script-location --only-binary=:all: -r "$INSTDIR\backend\requirements.txt"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "离线安装 Python 依赖轮子失败（退出码：$0）。$\r$\n请确认磁盘空间充足且未被安全软件拦截，然后重新运行安装程序。"
    Abort
  ${EndIf}

  ; Verify core imports and SQLite FTS5 offline right after wheel installation
  DetailPrint "正在校验后端运行环境与核心依赖..."
  nsExec::ExecToLog '"$INSTDIR\python\python.exe" "$INSTDIR\scripts\self_check.py"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "后端依赖自检失败（退出码：$0）。请重新运行安装程序。"
    Abort
  ${EndIf}

  ; Create Uninstaller & Add/Remove Programs metadata
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DisplayName" "${PRODUCT_NAME}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "Publisher" "${PRODUCT_PUBLISHER}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DataDir" "$DataDir"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "创建桌面与开始菜单快捷方式" SecShortcuts
  SetShellVarContext current
  SetOutPath "$INSTDIR"

  ; Start Menu folder
  CreateDirectory "$SMPROGRAMS\${PRODUCT_SHORT_NAME}"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\启动论文管理系统.lnk" "$INSTDIR\启动论文管理系统.bat" "" "" 0 SW_SHOWNORMAL "" "启动论文管理系统并打开浏览器 (http://127.0.0.1:8765)"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\停止论文管理系统.lnk" "$INSTDIR\停止论文管理系统.bat" "" "" 0 SW_SHOWNORMAL "" "停止论文管理系统本地后端服务"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\初始化管理员向导.lnk" "$INSTDIR\初始化管理员向导.bat" "" "" 0 SW_SHOWNORMAL "" "首次运行在本机现场创建管理员账号（无默认口令）"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\检测LibreOffice.lnk" "$INSTDIR\检测LibreOffice.bat" "" "" 0 SW_SHOWNORMAL "" "检测本机 LibreOffice 并获取免费安装指引"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\使用说明.lnk" "$INSTDIR\使用说明.txt" "" "" 0 SW_SHOWNORMAL "" "查看论文管理系统中文使用与配置说明"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_SHORT_NAME}\卸载论文管理系统.lnk" "$INSTDIR\Uninstall.exe" "" "" 0 SW_SHOWNORMAL "" "卸载论文管理系统（默认保留论文数据目录）"

  ; Desktop shortcuts
  CreateShortCut "$DESKTOP\启动论文管理系统.lnk" "$INSTDIR\启动论文管理系统.bat" "" "" 0 SW_SHOWNORMAL "" "启动论文管理系统 (http://127.0.0.1:8765)"
  CreateShortCut "$DESKTOP\停止论文管理系统.lnk" "$INSTDIR\停止论文管理系统.bat" "" "" 0 SW_SHOWNORMAL "" "停止论文管理系统本地服务"
SectionEnd

Section /o "注册为 Windows 服务（开机自启，配合 Tailscale 远程访问）" SecService
  DetailPrint "正在注册 Windows 服务 ${PRODUCT_SERVICE_ID}（基于 WinSW）..."
  nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" stop'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" uninstall'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" install'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "Windows 服务注册失败（退出码：$0）。$\r$\n主程序已正常安装，您可先通过快捷方式启动，或稍后以管理员身份运行 scripts\install-service.bat 重试。"
  ${Else}
    DetailPrint "正在启动 Windows 服务 ${PRODUCT_SERVICE_ID}..."
    nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" start'
    Pop $1
    ${If} $1 != 0
      MessageBox MB_OK|MB_ICONEXCLAMATION "Windows 服务已注册，但自动启动返回退出码 $1。$\r$\n请检查 $INSTDIR\logs\service 日志或确认 8765 端口未被占用。"
    ${EndIf}
  ${EndIf}
SectionEnd

; Component descriptions
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "安装后端核心代码、前端生产构建产物、官方 Python 3.12.10 Embeddable 及全部离线依赖轮子（安装全程无需联网）。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecShortcuts} "在桌面和开始菜单创建启动、停止、首次初始化向导、LibreOffice 检测与使用说明快捷方式。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecService} "可选项（默认不勾选）：通过免费开源 WinSW 将后端注册为开机自启 Windows 服务，适合配合 Tailscale serve 无人值守远程访问。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; ============================================================================
; Uninstaller (Preserves user data directory by default; requires opt-in + double confirmation to delete)
; ============================================================================
Function un.onInit
  SetRegView 64
  SetShellVarContext current
  StrCpy $DeleteUserData "0"

  ReadRegStr $UnDataDir HKLM "${PRODUCT_UNINST_KEY}" "DataDir"
  ${If} $UnDataDir == ""
    StrCpy $UnDataDir "$LOCALAPPDATA\ThesisManager\data"
  ${EndIf}
FunctionEnd

Function un.DataOptionPage
  !insertmacro MUI_HEADER_TEXT "卸载 ${PRODUCT_NAME}" "卸载将删除程序文件；您的论文数据目录默认完整保留。"

  nsDialogs::Create 1018
  Pop $UnDataDialog
  ${If} $UnDataDialog == error
    Abort
  ${EndIf}

  ${NSD_CreateLabel} 0 0 100% 30u "将从以下位置移除程序文件、内置 Python 运行环境、快捷方式与 Windows 服务（如已注册）：$\r$\n$INSTDIR"
  Pop $0

  ${NSD_CreateLabel} 0 36u 100% 24u "独立论文数据目录位置：$\r$\n$UnDataDir"
  Pop $0

  ${NSD_CreateCheckbox} 0 68u 100% 18u "同时永久删除上述论文数据目录（危险操作，默认不勾选！）"
  Pop $UnDeleteCheckbox
  ${NSD_Uncheck} $UnDeleteCheckbox

  ${NSD_CreateLabel} 0 92u 100% 36u "安全提示：$\r$\n• 默认不勾选上述选项，卸载后您的 SQLite 数据库、全部文献原件、笔记与审计日志将 100% 保留。$\r$\n• 如确需彻底清理数据，勾选后点击“卸载”还将弹出两次强确认警告。"
  Pop $0

  nsDialogs::Show
FunctionEnd

Function un.DataOptionPageLeave
  StrCpy $DeleteUserData "0"
  ${NSD_GetState} $UnDeleteCheckbox $0
  ${If} $0 == ${BST_CHECKED}
    MessageBox MB_YESNO|MB_ICONEXCLAMATION|MB_DEFBUTTON2 "【第一次强确认】您勾选了同时删除论文数据目录：$\r$\n$UnDataDir$\r$\n$\r$\n此操作将永久删除全部文献、数据库、附件与密钥且无法恢复！$\r$\n建议点击“否”以保留全部论文数据。确定要删除吗？" IDYES _un_confirm2
    ${NSD_Uncheck} $UnDeleteCheckbox
    StrCpy $DeleteUserData "0"
    Return

    _un_confirm2:
    MessageBox MB_YESNO|MB_ICONSTOP|MB_DEFBUTTON2 "【第二次最终确认】请再次确认您已完成完整备份！$\r$\n点击“是”将在卸载过程中永久清空并删除：$\r$\n$UnDataDir$\r$\n$\r$\n真的要永久删除全部论文数据吗？" IDYES _un_confirmed
    ${NSD_Uncheck} $UnDeleteCheckbox
    StrCpy $DeleteUserData "0"
    Return

    _un_confirmed:
    StrCpy $DeleteUserData "1"
  ${EndIf}
FunctionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current

  ; 1. Stop and remove Windows service if installed
  ${If} ${FileExists} "$INSTDIR\service\ThesisManagerService.exe"
    DetailPrint "正在停止并移除 Windows 服务 ${PRODUCT_SERVICE_ID}（如已注册）..."
    nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" stop'
    Pop $0
    nsExec::ExecToLog '"$INSTDIR\service\ThesisManagerService.exe" uninstall'
    Pop $0
  ${EndIf}

  ; 2. Stop any running manual backend process
  ${If} ${FileExists} "$INSTDIR\scripts\stop-server.ps1"
    DetailPrint "正在停止运行中的论文管理系统进程..."
    nsExec::ExecToLog 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\stop-server.ps1" -Silent'
    Pop $0
  ${EndIf}

  ; 3. Remove shortcuts
  DetailPrint "正在清理开始菜单与桌面快捷方式..."
  Delete "$DESKTOP\启动论文管理系统.lnk"
  Delete "$DESKTOP\停止论文管理系统.lnk"
  RMDir /r "$SMPROGRAMS\${PRODUCT_SHORT_NAME}"

  ; 4. Remove program files (never touching $UnDataDir here)
  DetailPrint "正在删除程序文件..."
  RMDir /r "$INSTDIR\backend"
  RMDir /r "$INSTDIR\frontend"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\wheels"
  RMDir /r "$INSTDIR\scripts"
  RMDir /r "$INSTDIR\service"
  RMDir /r "$INSTDIR\logs"
  Delete "$INSTDIR\.env"
  Delete "$INSTDIR\.env.example"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\启动论文管理系统.bat"
  Delete "$INSTDIR\停止论文管理系统.bat"
  Delete "$INSTDIR\初始化管理员向导.bat"
  Delete "$INSTDIR\检测LibreOffice.bat"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"

  ; 5. Remove registry entries
  DeleteRegKey HKLM "${PRODUCT_UNINST_KEY}"

  ; 6. Only delete user data directory if user explicitly opted in AND passed double confirmation
  ${If} $DeleteUserData == "1"
    StrLen $0 "$UnDataDir"
    ${If} $0 > 4
      DetailPrint "按用户二次强确认，正在删除论文数据目录：$UnDataDir"
      RMDir /r "$UnDataDir"
    ${EndIf}
  ${Else}
    DetailPrint "已完整保留论文数据目录：$UnDataDir"
  ${EndIf}
SectionEnd
