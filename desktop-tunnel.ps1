<#
.SYNOPSIS
  为「英雄对决」桌面版（便携版 / 安装版）开启或关闭 cpolar 内网穿透。

.DESCRIPTION
  - 需要先在房主电脑上装好 cpolar 并配置 authtoken（同一账号只需配置一次）；
  - 自动找到正在运行的桌面版（读取 %APPDATA%\HeroBattle\runtime.json 的端口）；
    如果桌面版还没启动，会自动启动程序并带 --tunnel 参数；
  - 通过本机接口 POST /api/tunnel 让桌面版自己拉起 cpolar 隧道，成功后打印公网地址；
  - 大厅每 15 秒刷新一次，会自动显示公网地址与复制按钮；
  - 同一 Wi-Fi / 手机热点联机不需要本脚本；
  - 关闭：加 -Stop 参数，或直接关闭桌面版（会一并关闭 cpolar）。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1 -Cpolar "C:\path\to\cpolar.exe"
  powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1 -Exe "D:\HeroBattle\release\HeroBattle-2.0.0-portable.exe"
  powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1 -Stop
#>
param(
  [string]$Exe = '',
  [string]$Cpolar = '',
  [switch]$Stop
)

$ErrorActionPreference = 'Stop'

function Write-Info([string]$msg) { Write-Host $msg }
function Write-WarnPy([string]$msg) { Write-Host $msg -ForegroundColor Yellow }
function Write-Ok([string]$msg) { Write-Host $msg -ForegroundColor Green }

function Get-RuntimePort {
  $rt = Join-Path $env:APPDATA 'HeroBattle\runtime.json'
  if (-not (Test-Path -LiteralPath $rt)) { return $null }
  try { $d = Get-Content -LiteralPath $rt -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $null }
  if (-not $d -or -not $d.port) { return $null }
  try {
    $info = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/api/info" -f $d.port) -TimeoutSec 3 -UseBasicParsing
    if ($info -and $info.ok) { return [int]$d.port }
  } catch { }
  return $null
}

function Find-Cpolar {
  $list = @()
  if ($Cpolar) { $list += $Cpolar }
  if ($env:CPOLAR_PATH) { $list += $env:CPOLAR_PATH }
  $list += (Join-Path $PSScriptRoot 'tools\cpolar\cpolar.exe')
  $list += 'D:\tools\cpolar\cpolar.exe'
  $list += (Join-Path $env:ProgramFiles 'cpolar\cpolar.exe')
  $list += (Join-Path $env:LOCALAPPDATA 'Programs\cpolar\cpolar.exe')
  foreach ($p in $list) {
    if ($p -and (Test-Path -LiteralPath $p)) { return $p }
  }
  $cmd = Get-Command cpolar.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  return $null
}

function Find-AppExe {
  $cands = @()
  if ($Exe) { $cands += $Exe }
  $parent = Split-Path $PSScriptRoot -Parent
  $cands += (Join-Path $PSScriptRoot '英雄对决.exe')
  $cands += (Join-Path $PSScriptRoot 'win-unpacked\英雄对决.exe')
  $cands += (Join-Path $PSScriptRoot 'release\win-unpacked\英雄对决.exe')
  $cands += (Join-Path $parent 'release\win-unpacked\英雄对决.exe')
  $cands += (Join-Path $env:LOCALAPPDATA 'Programs\英雄对决\英雄对决.exe')
  $cands += (Join-Path $env:LOCALAPPDATA 'Programs\HeroBattle\英雄对决.exe')
  $cands += (Join-Path $env:LOCALAPPDATA 'Programs\herobattle\英雄对决.exe')
  $cands += (Join-Path $env:ProgramFiles '英雄对决\英雄对决.exe')
  foreach ($p in $cands) {
    if ($p -and (Test-Path -LiteralPath $p)) { return $p }
  }
  foreach ($dir in @($PSScriptRoot, (Join-Path $PSScriptRoot 'release'), (Join-Path $parent 'release'))) {
    if (Test-Path -LiteralPath $dir) {
      $hit = Get-ChildItem -LiteralPath $dir -Filter 'HeroBattle-*-portable.exe' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
      if ($hit) { return $hit.FullName }
    }
  }
  return $null
}

$port = Get-RuntimePort

if ($Stop) {
  if (-not $port) {
    Write-Info '英雄对决桌面版当前没有在运行，无需关闭穿透。'
    exit 0
  }
  try {
    $r = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/api/tunnel" -f $port) -Method Post `
      -ContentType 'application/json' -Body (@{ action = 'stop' } | ConvertTo-Json -Compress) `
      -UseBasicParsing -TimeoutSec 20
    Write-Ok '已关闭内网穿透（桌面版和局域网直连不受影响）。'
    exit 0
  } catch {
    Write-WarnPy ("关闭穿透失败：" + $_.Exception.Message)
    exit 1
  }
}

$cpolarPath = Find-Cpolar
if (-not $cpolarPath) {
  Write-WarnPy '未找到 cpolar.exe。内网穿透需要先在房主电脑上安装 cpolar（只装一次）：'
  Write-Info '  1) 在本脚本目录执行：powershell -NoProfile -ExecutionPolicy Bypass -File .\install-cpolar.ps1'
  Write-Info '     （或从 https://www.cpolar.com/download 下载官方 Windows 版并安装）'
  Write-Info '  2) 注册 cpolar 账号后配置 authtoken：cpolar authtoken <你的token>'
  Write-Info '  3) 重新运行本脚本。'
  Write-Info '提示：同一 Wi-Fi / 手机热点联机不需要 cpolar，直接用大厅里的局域网地址即可。'
  exit 1
}

$started = $false
if (-not $port) {
  $appExe = Find-AppExe
  if (-not $appExe) {
    Write-WarnPy '没有检测到正在运行的「英雄对决」桌面版，也没找到程序 exe。'
    Write-Info '请先把本脚本和便携版 exe 放在同一个文件夹（或使用安装版），或先启动游戏后重试。'
    exit 1
  }
  Write-Info ("启动桌面版并开启穿透：" + $appExe)
  Start-Process -FilePath $appExe -ArgumentList '--tunnel' | Out-Null
  $deadline = (Get-Date).AddSeconds(45)
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 800
    $port = Get-RuntimePort
    if ($port) { break }
  }
  if (-not $port) {
    Write-WarnPy '等待桌面版启动超时，请确认游戏窗口已正常打开后重试。'
    exit 1
  }
  $started = $true
}

Write-Info ("已连接桌面版：http://127.0.0.1:" + $port + "（cpolar：" + $cpolarPath + "）")
$body = @{ action = 'start'; cpolar = $cpolarPath } | ConvertTo-Json -Compress
$resp = $null
try {
  $resp = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/api/tunnel" -f $port) -Method Post `
    -ContentType 'application/json' -Body $body -UseBasicParsing -TimeoutSec 90
} catch {
  Write-WarnPy ("请求桌面版开启穿透失败：" + $_.Exception.Message)
  exit 1
}

if ($resp -and $resp.publicUrl) {
  Write-Host ''
  Write-Ok ("公网地址：" + $resp.publicUrl)
  Write-Host '把大厅里的 4 位房间号 + 这个公网地址发给好友，好友用浏览器打开即可加入（不在同一 Wi-Fi 也能连）。'
  Write-Host '大厅约 15 秒内会自动显示这个公网地址，并带「复制公网地址」按钮。'
  Write-Host '注意：cpolar 免费版每次重新开启地址都会变化；关闭桌面版会一并关闭穿透。'
  if ($started) { Write-Host '（桌面版是本次脚本启动的，直接关游戏窗口即可停止穿透）' }
  exit 0
}

$err = if ($resp) { $resp.error } else { '未知错误' }
Write-WarnPy ("开启内网穿透失败：" + $err)
Write-Info '局域网直连不受影响；请确认 cpolar 已配置 authtoken 且本机能访问外网。'
exit 1
