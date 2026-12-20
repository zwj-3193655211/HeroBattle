<#
  HeroBattle - 关闭本项目所有后台进程

  会关掉：
    1) 监听指定端口的游戏服务（默认 8010，含它拉起的 cpolar 隧道）
    2) 训练 / 评估进程（python sim\... 或 sim/... 的脚本）
    3) 训练用的 node worker（sim\hb-env.mjs --worker）
    4) 仓库目录下启动的 node 进程（server.mjs 等）

  用法：
    powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -DryRun
    powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -Ports 8010,8000
#>
param(
  # 只列出将要关闭的进程，不真的杀
  [switch]$DryRun,
  # 要关掉的服务端口
  [int[]]$Ports = @(8010)
)

$ErrorActionPreference = 'Continue'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

# 仓库路径在命令行里可能写成 D:\HeroBattle 或 D:/HeroBattle
$repoPattern = [regex]::Escape($RepoRoot).Replace('\\', '[\\/]')
# 训练与评估脚本都是相对仓库根启动的（sim\runs\xxx.py），只能按 sim 目录特征匹配
$simScriptPattern = '(?i)(^|[\\/])sim[\\/][^"]*\.py'

# ---------- 收集监听端口的 PID ----------
$portOwners = @{}
foreach ($port in $Ports) {
  netstat -ano | Select-String ":$port\s" | ForEach-Object {
    $parts = ($_ -split '\s+') | Where-Object { $_ }
    if ($parts.Count -ge 5 -and $parts[3] -eq 'LISTENING') {
      $pid_ = [int]$parts[4]
      $portOwners[$pid_] = $port
    }
  }
}

# ---------- 分类所有进程 ----------
$targets = @()
foreach ($p in (Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
  $cmd = [string]$p.CommandLine
  if (-not $cmd) { continue }
  $name = [string]$p.Name
  $why = $null

  if ($portOwners.ContainsKey([int]$p.ProcessId)) {
    $why = "监听端口 $($portOwners[[int]$p.ProcessId]) 的服务"
  }
  elseif ($name -ieq 'cpolar.exe' -and $cmd -match '(?i)http\s+-log=stdout') {
    $why = '内网穿透隧道（cpolar）'
  }
  elseif ($name -ieq 'node.exe' -and $cmd -match '(?i)hb-env\.mjs') {
    $why = '训练 worker（hb-env.mjs）'
  }
  elseif (($name -ieq 'python.exe' -or $name -ieq 'pythonw.exe') -and $cmd -match $simScriptPattern) {
    $why = '训练 / 评估脚本'
  }
  elseif (($name -ieq 'node.exe' -or $name -ieq 'python.exe') -and $cmd -match $repoPattern) {
    $why = '仓库目录下启动的进程'
  }

  if ($why) {
    $targets += [pscustomobject]@{
      Id       = [int]$p.ProcessId
      Name     = $name
      Why      = $why
      Command  = ($cmd -replace '\s+', ' ').Trim()
    }
  }
}

# ---------- 展示 / 执行 ----------
Write-Host ''
if ($targets.Count -eq 0) {
  Write-Host 'HeroBattle 后台进程：没有需要关闭的进程。' -ForegroundColor Green
  Write-Host ''
  exit 0
}

Write-Host 'HeroBattle 后台进程：' -ForegroundColor Cyan
Write-Host ('-' * 78)
foreach ($t in ($targets | Sort-Object Why, Id)) {
  $short = if ($t.Command.Length -gt 62) { $t.Command.Substring(0, 62) + '…' } else { $t.Command }
  Write-Host ('  [{0,6}] {1,-12} {2}' -f $t.Id, $t.Name, $t.Why)
  Write-Host ('           {0}' -f $short) -ForegroundColor DarkGray
}
Write-Host ('-' * 78)

if ($DryRun) {
  Write-Host 'DryRun：没有关闭任何进程。去掉 -DryRun 才会真正结束它们。' -ForegroundColor Yellow
  Write-Host ''
  exit 0
}

# 先结束训练类，再结束服务（服务树里含 cpolar）
$order = @('训练 / 评估脚本', '训练 worker（hb-env.mjs）', '内网穿透隧道（cpolar）', '监听端口 8010 的服务', '仓库目录下启动的进程')
foreach ($bucket in $order) {
  foreach ($t in ($targets | Where-Object { $_.Why -like "$bucket*" })) {
    & taskkill /PID $t.Id /T /F 2>&1 | Out-Null
  }
}
# 兜底：剩下的按 PID 再清一遍
foreach ($t in $targets) {
  if (Get-Process -Id $t.Id -ErrorAction SilentlyContinue) {
    Stop-Process -Id $t.Id -Force -ErrorAction SilentlyContinue
  }
}
Start-Sleep -Milliseconds 600

$still = @($targets | Where-Object { Get-Process -Id $_.Id -ErrorAction SilentlyContinue })
Write-Host ''
if ($still.Count -eq 0) {
  Write-Host ('已关闭 {0} 个后台进程。' -f $targets.Count) -ForegroundColor Green
} else {
  Write-Host ('已关闭 {0} 个进程，{1} 个没成功（可能需要管理员权限）：' -f ($targets.Count - $still.Count), $still.Count) -ForegroundColor Yellow
  foreach ($t in $still) { Write-Host ('  仍在运行：[{0}] {1} {2}' -f $t.Id, $t.Name, $t.Why) }
}
Write-Host '（重新启动游戏：play.cmd 或 node server.mjs）' -ForegroundColor DarkGray
Write-Host ''
