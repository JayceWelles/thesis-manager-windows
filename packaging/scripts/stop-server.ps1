#Requires -Version 5.1
param(
    [switch]$Silent
)

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Split-Path -Parent $ScriptDir
$PythonExe = [System.IO.Path]::GetFullPath((Join-Path $InstallDir "python\python.exe"))
$EnvFile = Join-Path $InstallDir ".env"

function Read-DataDir {
    if (Test-Path -LiteralPath $EnvFile) {
        foreach ($line in (Get-Content -LiteralPath $EnvFile -Encoding UTF8)) {
            $trim = $line.Trim()
            if ($trim.StartsWith("THESIS_DATA_DIR=")) {
                $val = $trim.Substring("THESIS_DATA_DIR=".Length).Trim().Trim('"').Trim("'")
                if ($val) {
                    if ([System.IO.Path]::IsPathRooted($val)) { return $val }
                    return [System.IO.Path]::GetFullPath((Join-Path $InstallDir $val))
                }
            }
        }
    }
    return (Join-Path $env:LOCALAPPDATA "ThesisManager\data")
}

$DataDir = Read-DataDir
$PidFile = Join-Path $DataDir "tmp\server.pid"
$StoppedAny = $false

# 1. Stop Windows Service if installed and running
$svc = Get-Service -Name "ThesisManager" -ErrorAction SilentlyContinue
if ($null -ne $svc -and $svc.Status -ne "Stopped") {
    if (-not $Silent) { Write-Host "[服务] 正在停止 Windows 服务 ThesisManager..." -ForegroundColor Cyan }
    try {
        Stop-Service -Name "ThesisManager" -Force -ErrorAction Stop
        $StoppedAny = $true
        if (-not $Silent) { Write-Host "[成功] Windows 服务 ThesisManager 已停止。" -ForegroundColor Green }
    } catch {
        if (-not $Silent) {
            Write-Host "[提示] 停止 Windows 服务需要管理员权限，请右键“以管理员身份运行”此脚本。" -ForegroundColor Yellow
        }
    }
}

# 2. Helper to verify a process belongs to THIS ThesisManager installation
function Stop-MatchedBackendProcess {
    param([int]$TargetPid)
    try {
        $cim = Get-CimInstance Win32_Process -Filter "ProcessId = $TargetPid" -ErrorAction SilentlyContinue
        if ($null -eq $cim) { return $false }
        $exePath = if ($cim.ExecutablePath) { [System.IO.Path]::GetFullPath($cim.ExecutablePath) } else { "" }
        $cmdLine = if ($cim.CommandLine) { $cim.CommandLine } else { "" }
        if ($exePath.Equals($PythonExe, [System.StringComparison]::OrdinalIgnoreCase) -and $cmdLine -match "app\.run") {
            Stop-Process -Id $TargetPid -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 800
            if (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue) {
                Stop-Process -Id $TargetPid -Force -ErrorAction SilentlyContinue
            }
            return $true
        }
    } catch {
        return $false
    }
    return $false
}

# 3. Check PID file first
if (Test-Path -LiteralPath $PidFile) {
    $rawPid = (Get-Content -LiteralPath $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    $parsedPid = 0
    if ($rawPid -and [int]::TryParse($rawPid.Trim(), [ref]$parsedPid)) {
        if (Stop-MatchedBackendProcess -TargetPid $parsedPid) {
            $StoppedAny = $true
            if (-not $Silent) { Write-Host "[成功] 已停止论文管理系统后端进程（PID: $parsedPid）。" -ForegroundColor Green }
        }
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}

# 4. Scan remaining python.exe processes belonging strictly to this install dir + app.run
$allProcs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue
foreach ($p in $allProcs) {
    if ($p.ExecutablePath) {
        $exeFull = [System.IO.Path]::GetFullPath($p.ExecutablePath)
        $cmd = if ($p.CommandLine) { $p.CommandLine } else { "" }
        if ($exeFull.StartsWith((Join-Path $InstallDir "python"), [System.StringComparison]::OrdinalIgnoreCase) -and $cmd -match "app\.run") {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            $StoppedAny = $true
            if (-not $Silent) { Write-Host "[成功] 已停止残留后端进程（PID: $($p.ProcessId)）。" -ForegroundColor Green }
        }
    }
}

if (-not $Silent) {
    if (-not $StoppedAny) {
        Write-Host "[状态] 未检测到正在运行的论文管理系统服务。" -ForegroundColor Yellow
    } else {
        Write-Host "论文管理系统已安全停止。您的数据完整保存在：$DataDir" -ForegroundColor Cyan
    }
    Start-Sleep -Seconds 2
}
exit 0
