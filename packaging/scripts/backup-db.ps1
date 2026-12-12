#Requires -Version 5.1
param(
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Split-Path -Parent $ScriptDir
$PythonExe = Join-Path $InstallDir "python\python.exe"
$EnvFile = Join-Path $InstallDir ".env"

$DataDir = Join-Path $env:LOCALAPPDATA "ThesisManager\data"
if (Test-Path -LiteralPath $EnvFile) {
    foreach ($line in (Get-Content -LiteralPath $EnvFile -Encoding UTF8)) {
        $trim = $line.Trim()
        if ($trim.StartsWith("THESIS_DATA_DIR=")) {
            $v = $trim.Substring("THESIS_DATA_DIR=".Length).Trim().Trim('"').Trim("'")
            if ($v) {
                $DataDir = if ([System.IO.Path]::IsPathRooted($v)) { $v } else { [System.IO.Path]::GetFullPath((Join-Path $InstallDir $v)) }
            }
        }
    }
}

$DbPath = Join-Path $DataDir "thesis_manager.db"
if (-not (Test-Path -LiteralPath $DbPath)) {
    Write-Host "[提示] 数据库文件尚未创建：$DbPath" -ForegroundColor Yellow
    Write-Host "请先至少启动一次论文管理系统后再执行备份。"
    exit 1
}

$BackupRoot = if ($OutputDir) { $OutputDir } else { Join-Path $DataDir "backups" }
New-Item -ItemType Directory -Force -Path $BackupRoot | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$DestDb = Join-Path $BackupRoot "thesis_manager_${Stamp}.db"

Write-Host "[热备中] 正在使用 SQLite Online Backup API 创建一致性快照..." -ForegroundColor Cyan
$env:PYTHONUTF8 = "1"
$env:PYTHONNOUSERSITE = "1"
$env:TM_SRC_DB = $DbPath
$env:TM_DST_DB = $DestDb

& $PythonExe -c @"
import hashlib, os, sqlite3
src_path = os.environ['TM_SRC_DB']
dst_path = os.environ['TM_DST_DB']
src = sqlite3.connect(src_path, timeout=30)
dst = sqlite3.connect(dst_path)
try:
    with dst:
        src.backup(dst)
    res = dst.execute('PRAGMA integrity_check;').fetchone()[0]
    if str(res).lower() != 'ok':
        raise RuntimeError(f'Backup integrity check failed: {res}')
finally:
    dst.close()
    src.close()
h = hashlib.sha256()
with open(dst_path, 'rb') as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b''):
        h.update(chunk)
print(f'OK|{os.path.getsize(dst_path)}|{h.hexdigest()}')
"@

if ($LASTEXITCODE -ne 0) {
    Write-Host "[失败] 数据库热备失败！" -ForegroundColor Red
    exit 1
}

Write-Host "[成功] 一致性快照已生成：$DestDb" -ForegroundColor Green
Write-Host "提示：完整容灾请同时备份 $DataDir\blobs 与 $DataDir\config 目录。" -ForegroundColor Cyan
exit 0
