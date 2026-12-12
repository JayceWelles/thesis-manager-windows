#Requires -Version 5.1
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[System.Net.WebRequest]::DefaultWebProxy = New-Object System.Net.WebProxy

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Split-Path -Parent $ScriptDir
$EnvFile = Join-Path $InstallDir ".env"

$BindHost = "127.0.0.1"
$Port = 8765
if (Test-Path -LiteralPath $EnvFile) {
    foreach ($line in (Get-Content -LiteralPath $EnvFile -Encoding UTF8)) {
        $trim = $line.Trim()
        if ($trim.StartsWith("THESIS_HOST=")) {
            $v = $trim.Substring("THESIS_HOST=".Length).Trim().Trim('"').Trim("'")
            if ($v) { $BindHost = $v }
        } elseif ($trim.StartsWith("THESIS_PORT=")) {
            $v = $trim.Substring("THESIS_PORT=".Length).Trim().Trim('"').Trim("'")
            $p = 0
            if ([int]::TryParse($v, [ref]$p)) { $Port = $p }
        }
    }
}

$BaseUrl = "http://${BindHost}:${Port}"
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  论文管理系统 (Thesis Manager) — 首次管理员初始化向导" -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "安全策略：系统无任何默认账号或预设密码，仅允许本机 127.0.0.1 直连初始化。"
Write-Host "目标地址：$BaseUrl"
Write-Host ""

try {
    $status = Invoke-RestMethod -Uri "$BaseUrl/api/v1/auth/setup-status" -Method Get -TimeoutSec 3
} catch {
    Write-Host "[提示] 尚未检测到运行中的后端服务，正在尝试自动启动..." -ForegroundColor Yellow
    & (Join-Path $ScriptDir "start-server.ps1") -NoBrowser
    Start-Sleep -Seconds 1
    try {
        $status = Invoke-RestMethod -Uri "$BaseUrl/api/v1/auth/setup-status" -Method Get -TimeoutSec 5
    } catch {
        Write-Host "[错误] 无法连接到本地后端服务 ($BaseUrl)。请先运行“启动论文管理系统.bat”。" -ForegroundColor Red
        Read-Host "按回车键退出"
        exit 1
    }
}

if ($status.initialized) {
    Write-Host "[已完成] 系统已存在管理员账号，无需重复初始化。" -ForegroundColor Green
    Write-Host "如忘记密码或需要维护，请查阅 README.md。"
    Read-Host "按回车键退出"
    exit 0
}

if (-not $status.setup_allowed) {
    Write-Host "[拦截] 当前连接不满足本机直连条件（仅允许 127.0.0.1 无代理直连初始化）。" -ForegroundColor Red
    Read-Host "按回车键退出"
    exit 1
}

while ($true) {
    $username = (Read-Host "请输入管理员用户名（2-64位，仅支持字母/数字/下划线/点/短横线）").Trim()
    if ($username -match '^[A-Za-z0-9_.\-]{2,64}$') { break }
    Write-Host "[格式错误] 用户名需为 2-64 位，仅允许 A-Z, a-z, 0-9, _, ., -" -ForegroundColor Yellow
}

while ($true) {
    $displayName = (Read-Host "请输入显示名称（例如：论文作者姓名）").Trim()
    if ($displayName.Length -ge 1 -and $displayName.Length -le 128) { break }
    Write-Host "[格式错误] 显示名称不能为空且不超过 128 个字符。" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "口令强度要求：长度 12-128 位，且至少包含大写字母、小写字母、数字、特殊字符中的 3 类。" -ForegroundColor Cyan

$plainPwd = ""
while ($true) {
    $sec1 = Read-Host "请设置高强度管理员密码（输入时不显示字符）" -AsSecureString
    $sec2 = Read-Host "请再次输入密码确认" -AsSecureString

    $bstr1 = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec1)
    $bstr2 = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec2)
    try {
        $p1 = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr1)
        $p2 = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr2)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr1)
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr2)
    }

    if ($p1 -ne $p2) {
        Write-Host "[不一致] 两次输入的密码不匹配，请重新输入。" -ForegroundColor Yellow
        continue
    }
    if ($p1.Length -lt 12 -or $p1.Length -gt 128) {
        Write-Host "[强度不足] 密码长度需在 12-128 位之间。" -ForegroundColor Yellow
        continue
    }
    $classes = 0
    if ($p1 -cmatch '[A-Z]') { $classes++ }
    if ($p1 -cmatch '[a-z]') { $classes++ }
    if ($p1 -match '[0-9]') { $classes++ }
    if ($p1 -match '[^A-Za-z0-9]') { $classes++ }
    if ($classes -lt 3) {
        Write-Host "[强度不足] 密码必须包含大写字母、小写字母、数字、特殊字符中的至少 3 类。" -ForegroundColor Yellow
        continue
    }
    $plainPwd = $p1
    break
}

$payload = @{
    username     = $username
    display_name = $displayName
    password     = $plainPwd
} | ConvertTo-Json -Compress
$plainPwd = $null

$bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
$payload = $null

try {
    $headers = @{
        "Origin" = $BaseUrl
        "Accept" = "application/json"
    }
    $res = Invoke-RestMethod -Uri "$BaseUrl/api/v1/auth/setup" `
        -Method Post `
        -ContentType "application/json; charset=utf-8" `
        -Headers $headers `
        -Body $bodyBytes `
        -TimeoutSec 10

    Write-Host ""
    Write-Host "========================================================" -ForegroundColor Green
    Write-Host "  [初始化成功] 管理员账号已创建！" -ForegroundColor Green
    Write-Host "========================================================" -ForegroundColor Green
    Write-Host "用户名  ：$($res.username)"
    Write-Host "显示名称：$($res.display_name)"
    Write-Host "访问地址：$BaseUrl"
    Write-Host "离线 API 文档（登录后访问）：$BaseUrl/api/v1/docs"
    Write-Host ""
    Write-Host "提示：请妥善保管您刚刚设置的密码；如需配置 Tailscale 远程访问或"
    Write-Host "创建 agent 只读/读写 Scoped API Token，请查阅 README.md。"
} catch {
    Write-Host ""
    Write-Host "[初始化失败] 服务端返回错误：" -ForegroundColor Red
    if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
        Write-Host $_.ErrorDetails.Message -ForegroundColor Yellow
    } else {
        Write-Host $_.Exception.Message -ForegroundColor Yellow
    }
    Read-Host "按回车键退出"
    exit 1
}

Read-Host "按回车键退出"
exit 0
