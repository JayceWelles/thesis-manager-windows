#Requires -Version 5.1
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  论文管理系统 — LibreOffice 环境检测工具" -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "说明：为控制安装包体积，基础安装包未捆绑 400-600MB 的 LibreOffice 完整套件。"
Write-Host "后续 Word (.docx) 统一转 PDF 导出流水线将调用本机免费开源的 LibreOffice。"
Write-Host ""

$candidates = @(
    "$env:ProgramFiles\LibreOffice\program\soffice.exe",
    "${env:ProgramFiles(x86)}\LibreOffice\program\soffice.exe"
)

$cmdInPath = Get-Command soffice.exe -ErrorAction SilentlyContinue
if ($null -ne $cmdInPath) {
    $candidates = @($cmdInPath.Source) + $candidates
}

$found = $null
foreach ($path in ($candidates | Select-Object -Unique)) {
    if ($path -and (Test-Path -LiteralPath $path)) {
        $found = $path
        break
    }
}

if ($found) {
    Write-Host "[已安装] 检测到本机 LibreOffice：" -ForegroundColor Green
    Write-Host "  路径：$found"
    try {
        $ver = & $found --version 2>&1
        if ($ver) { Write-Host "  版本：$ver" }
    } catch { }
    Write-Host ""
    Write-Host "状态正常，无需额外安装。" -ForegroundColor Green
} else {
    Write-Host "[未检测到] 本机尚未安装 LibreOffice。" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "推荐免费开源安装方式（任选其一）：" -ForegroundColor Cyan
    Write-Host "  方式 1（推荐，Win11 自带 winget 一键安装）："
    Write-Host "    在 PowerShell / 终端中执行："
    Write-Host "    winget install --id TheDocumentFoundation.LibreOffice -e" -ForegroundColor White
    Write-Host ""
    Write-Host "  方式 2（官网离线安装包）："
    Write-Host "    访问 https://www.libreoffice.org/download/download-libreoffice/"
    Write-Host "    下载 Windows (64-bit) MSI 安装包并按默认路径安装即可。"
    Write-Host ""
    Write-Host "安装完成后重新运行本工具即可验证。"
}

Write-Host ""
Read-Host "按回车键退出"
exit 0
