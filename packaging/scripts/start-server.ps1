#Requires -Version 5.1
param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[System.Net.WebRequest]::DefaultWebProxy = New-Object System.Net.WebProxy

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $InstallDir "backend"
$PythonExe = Join-Path $InstallDir "python\python.exe"
$EnvFile = Join-Path $InstallDir ".env"

function Read-DotEnv {
    param([string]$Path)
    $map = @{}
    if (Test-Path -LiteralPath $Path) {
        $lines = Get-Content -LiteralPath $Path -Encoding UTF8
        foreach ($line in $lines) {
            $trim = $line.Trim()
            if (-not $trim -or $trim.StartsWith("#")) { continue }
            $idx = $trim.IndexOf("=")
            if ($idx -gt 0) {
                $k = $trim.Substring(0, $idx).Trim()
                $v = $trim.Substring($idx + 1).Trim()
                if (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'"))) {
                    if ($v.Length -ge 2) { $v = $v.Substring(1, $v.Length - 2) }
                }
                $map[$k] = $v
            }
        }
    }
    return $map
}

function Test-BackendReady {
    param([string]$BindHost, [int]$Port)
    try {
        $url = "http://${BindHost}:${Port}/api/v1/auth/setup-status"
        $resp = Invoke-RestMethod -Uri $url -Method Get -TimeoutSec 2 -ErrorAction Stop
        return $resp
    } catch {
        return $null
    }
}

function Test-TcpPortInUse {
    param([string]$BindHost, [int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($BindHost, $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(300, $false)) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

if (-not (Test-Path -LiteralPath $PythonExe)) {
    Write-Host "[错误] 未找到内置 Python 运行时：$PythonExe" -ForegroundColor Red
    Write-Host "请重新运行安装程序修复安装。" -ForegroundColor Yellow
    Read-Host "按回车键退出"
    exit 1
}

$cfg = Read-DotEnv -Path $EnvFile
$BindHost = if ($cfg.ContainsKey("THESIS_HOST") -and $cfg["THESIS_HOST"]) { $cfg["THESIS_HOST"] } else { "127.0.0.1" }
$PortStr = if ($cfg.ContainsKey("THESIS_PORT") -and $cfg["THESIS_PORT"]) { $cfg["THESIS_PORT"] } else { "8765" }
$Port = 8765
if (-not [int]::TryParse($PortStr, [ref]$Port)) { $Port = 8765 }

# Enforce loopback binding notice (backend app/run.py also strictly enforces this)
if ($BindHost -notin @("127.0.0.1", "localhost", "::1")) {
    Write-Host "[安全拦截] .env 中 THESIS_HOST=$BindHost 不是回环地址！严禁绑定 0.0.0.0 或网卡 IP。" -ForegroundColor Red
    Write-Host "请将 $EnvFile 中的 THESIS_HOST 改回 127.0.0.1；远程访问请使用 tailscale serve。" -ForegroundColor Yellow
    Read-Host "按回车键退出"
    exit 1
}

$DataDir = if ($cfg.ContainsKey("THESIS_DATA_DIR") -and $cfg["THESIS_DATA_DIR"]) {
    $cfg["THESIS_DATA_DIR"]
} else {
    Join-Path $env:LOCALAPPDATA "ThesisManager\data"
}
if (-not [System.IO.Path]::IsPathRooted($DataDir)) {
    $DataDir = [System.IO.Path]::GetFullPath((Join-Path $InstallDir $DataDir))
}

$LogsDir = Join-Path $DataDir "logs"
$TmpDir = Join-Path $DataDir "tmp"
New-Item -ItemType Directory -Force -Path $LogsDir, $TmpDir | Out-Null
$PidFile = Join-Path $TmpDir "server.pid"
$StdOutLog = Join-Path $LogsDir "server-stdout.log"
$StdErrLog = Join-Path $LogsDir "server-stderr.log"
$TargetUrl = "http://${BindHost}:${Port}"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  论文管理系统 (Thesis Manager) v1.0.0" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "程序目录：$InstallDir"
Write-Host "数据目录：$DataDir"
Write-Host "监听地址：$TargetUrl（严格仅绑定本机回环）"
Write-Host ""

# 1. Check if Windows Service is installed & running
$svc = Get-Service -Name "ThesisManager" -ErrorAction SilentlyContinue
if ($null -ne $svc -and $svc.Status -eq "Running") {
    Write-Host "[状态] Windows 服务 ThesisManager 正在后台运行。" -ForegroundColor Green
    $status = Test-BackendReady -BindHost $BindHost -Port $Port
    if ($null -ne $status -and -not $status.initialized) {
        Write-Host "[提示] 系统尚未创建管理员账号（无默认密码），请运行“初始化管理员向导.bat”完成初始化。" -ForegroundColor Yellow
    }
    if (-not $NoBrowser) {
        Start-Process $TargetUrl
    }
    exit 0
}

# 2. Check if already running on target port
$existing = Test-BackendReady -BindHost $BindHost -Port $Port
if ($null -ne $existing) {
    Write-Host "[状态] 论文管理系统后端已在 $TargetUrl 运行中。" -ForegroundColor Green
    if (-not $existing.initialized) {
        Write-Host "[提示] 尚未创建管理员账号（无默认密码），请运行“初始化管理员向导.bat”完成首次设置。" -ForegroundColor Yellow
    }
    if (-not $NoBrowser) {
        Start-Process $TargetUrl
    }
    exit 0
}

# 3. Check if another unrelated program occupies the port
if (Test-TcpPortInUse -BindHost $BindHost -Port $Port) {
    Write-Host "[启动失败] 端口 ${BindHost}:${Port} 已被其他程序占用！" -ForegroundColor Red
    Write-Host "解决方法：" -ForegroundColor Yellow
    Write-Host "  1. 关闭占用 $Port 端口的程序；或"
    Write-Host "  2. 编辑 $EnvFile ，修改 THESIS_PORT=<其他可用端口>（例如 8766）后重试。"
    Read-Host "按回车键退出"
    exit 1
}

# 4. Launch backend via python.exe -m app.run (keeps app/run.py loopback & port validation)
Write-Host "[启动中] 正在启动本地后端服务..." -ForegroundColor Cyan
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8:replace"
$env:PYTHONNOUSERSITE = "1"

$proc = Start-Process -FilePath $PythonExe `
    -ArgumentList @("-m", "app.run") `
    -WorkingDirectory $BackendDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $StdOutLog `
    -RedirectStandardError $StdErrLog `
    -PassThru

Set-Content -LiteralPath $PidFile -Value $proc.Id -Encoding ASCII

$ready = $null
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if ($proc.HasExited) {
        Write-Host ""
        Write-Host "[启动失败] 后端进程提前退出（退出码：$($proc.ExitCode)）。" -ForegroundColor Red
        if (Test-Path -LiteralPath $StdErrLog) {
            Write-Host "--- 错误日志 ($StdErrLog) ---" -ForegroundColor Yellow
            Get-Content -LiteralPath $StdErrLog -Tail 30 -Encoding UTF8 | ForEach-Object { Write-Host $_ }
        }
        if (Test-Path -LiteralPath $StdOutLog) {
            Write-Host "--- 输出日志 ($StdOutLog) ---" -ForegroundColor Yellow
            Get-Content -LiteralPath $StdOutLog -Tail 20 -Encoding UTF8 | ForEach-Object { Write-Host $_ }
        }
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        Read-Host "按回车键退出"
        exit 1
    }
    $ready = Test-BackendReady -BindHost $BindHost -Port $Port
    if ($null -ne $ready) {
        break
    }
}

if ($null -eq $ready) {
    Write-Host "[警告] 后端进程（PID: $($proc.Id)）已启动，但 20 秒内未收到健康响应。" -ForegroundColor Yellow
    Write-Host "请检查日志：$StdErrLog" -ForegroundColor Yellow
    Read-Host "按回车键退出"
    exit 1
}

Write-Host "[成功] 论文管理系统已启动（PID: $($proc.Id)）。" -ForegroundColor Green
Write-Host "访问地址：$TargetUrl" -ForegroundColor Green
Write-Host "运行日志：$LogsDir"
Write-Host "停止方式：双击桌面或开始菜单中的“停止论文管理系统”。"
Write-Host ""
if (-not $ready.initialized) {
    Write-Host "============================================================" -ForegroundColor Yellow
    Write-Host "  [首次运行提示] 系统无默认账号与口令！" -ForegroundColor Yellow
    Write-Host "  请运行安装目录或开始菜单中的“初始化管理员向导”创建管理员账号。" -ForegroundColor Yellow
    Write-Host "============================================================" -ForegroundColor Yellow
}

if (-not $NoBrowser) {
    Start-Process $TargetUrl
}
Start-Sleep -Seconds 2
exit 0
