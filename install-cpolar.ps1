<#
.SYNOPSIS
  下载 cpolar 官方免安装版到项目的 tools\cpolar\（可选，仅跨网络联机时房主需要）。

.DESCRIPTION
  - 从 cpolar 官网下载 Windows 64 位 zip，解压出 cpolar.exe 到 tools\cpolar\；
  - 不需要管理员权限，不修改系统 PATH / 注册表，只影响当前项目目录；
  - 已存在时跳过，加 -Force 可重新下载；
  - 首次使用需要 cpolar 账号：注册后执行一次 cpolar authtoken <token>。
  - 同一 Wi-Fi / 热点的局域网对战不需要 cpolar，服务没装时会自动跳过穿透。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install-cpolar.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install-cpolar.ps1 -Force
#>
param(
  [string]$Destination = '',
  [string]$ZipUrl = 'https://www.cpolar.com/static/downloads/cpolar-stable-windows-amd64.zip',
  [string]$FallbackUrl = 'https://www.cpolar.com/static/downloads/releases/3.3.12/cpolar-stable-windows-amd64.zip',
  [switch]$Force
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
if (-not $Destination) { $Destination = Join-Path $PSScriptRoot 'tools\cpolar' }
$exePath = Join-Path $Destination 'cpolar.exe'
$installed = $false

if (Test-Path -LiteralPath $exePath) {
  if (-not $Force) {
    Write-Host "cpolar 已存在：$exePath"
    $installed = $true
  }
}

if (-not $installed) {
  New-Item -ItemType Directory -Force -Path $Destination | Out-Null
  $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("cpolar-" + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  try {
    $zip = Join-Path $tmp 'cpolar.zip'
    $downloaded = $false
    foreach ($url in @($ZipUrl, $FallbackUrl)) {
      if (-not $url) { continue }
      try {
        Write-Host "下载 cpolar：$url"
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 180
        if ((Test-Path -LiteralPath $zip) -and ((Get-Item -LiteralPath $zip).Length -gt 1000000)) {
          $downloaded = $true
          break
        }
        Write-Host '下载文件异常，尝试备用地址…'
      } catch {
        Write-Host "下载失败：$($_.Exception.Message)"
      }
    }
    if (-not $downloaded) {
      throw 'cpolar 下载失败。请检查网络，或从 https://www.cpolar.com/download 手动下载 zip 并解压到 tools\cpolar\。'
    }
    Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
    $found = Get-ChildItem -Path $tmp -Filter 'cpolar.exe' -Recurse -File | Select-Object -First 1
    if (-not $found) {
      throw '压缩包内没有找到 cpolar.exe。请从 https://www.cpolar.com/download 手动下载。'
    }
    Copy-Item -LiteralPath $found.FullName -Destination $exePath -Force
    Write-Host "已安装：$exePath"
  } finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  }
}

try {
  & $exePath version
} catch {
  Write-Host "无法执行 cpolar version：$($_.Exception.Message)"
}

Write-Host ''
Write-Host '下一步（仅跨网络联机需要）：'
Write-Host '  1. 在 https://dashboard.cpolar.com 免费注册 / 登录，复制页面上的 authtoken'
Write-Host "  2. 在本项目目录执行一次：& '$exePath' authtoken <你的token>"
Write-Host '  3. 重新运行 play.cmd 或 node server.mjs，启动时会自动检测 tools\cpolar\cpolar.exe 并开启穿透'
Write-Host '说明：同一 Wi-Fi / 热点的局域网对战不需要 cpolar，未安装时服务会自动跳过穿透。'
