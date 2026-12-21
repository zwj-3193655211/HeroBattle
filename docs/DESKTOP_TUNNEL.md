# 桌面版内网穿透使用说明（便携版 / 安装版）

## 什么时候需要

- **同一 Wi-Fi / 手机热点**：不需要。大厅里显示的「局域网地址 + 房间号」直接给好友用浏览器打开即可。
- **好友在 4G / 异地网络**：房主电脑需要开启 cpolar 内网穿透，把**公网地址 + 房间号**发给好友。加入的玩家只用浏览器，不需要装任何东西。

> 桌面版（`HeroBattle-*-portable.exe` / `HeroBattle-*-setup.exe`）默认**不自动开启**穿透，只保留局域网直连；需要跨网络时用下面的配套脚本开启。

## 一次性准备（房主电脑）

1. **安装 cpolar**（只需一次）：在放有 `install-cpolar.ps1` 的目录执行：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install-cpolar.ps1
   ```

   也可以从 <https://www.cpolar.com/download> 下载官方 Windows 安装包。脚本方式会把 `cpolar.exe` 放到 `tools\cpolar\`（不写 PATH、不改注册表）。

2. **配置 authtoken**（只需一次）：注册 cpolar 账号，在控制台复制 authtoken，然后执行：

   ```powershell
   # 用 install-cpolar.ps1 装的：
   & '.\tools\cpolar\cpolar.exe' authtoken <你的token>
   # 用官方安装包装的：
   cpolar authtoken <你的token>
   ```

## 开启穿透：双击配套脚本（推荐）

双击 `desktop-tunnel.cmd`，或在 PowerShell 执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1
```

脚本会：

1. 自动查找 `cpolar.exe`（`-Cpolar` 参数 → `CPOLAR_PATH` → 脚本同目录 `tools\cpolar\` → `D:\tools\cpolar\` → Program Files → PATH）；
2. 找到正在运行的桌面版（读取 `%APPDATA%\HeroBattle\runtime.json` 里的随机端口）；如果桌面版还没启动，会自动启动程序并带 `--tunnel` 参数；
3. 调用本机接口 `POST http://127.0.0.1:<端口>/api/tunnel`（`action:"start"`），让桌面版自己拉起 `cpolar http <端口>`；
4. 成功后打印公网地址；大厅约 15 秒内自动刷新出这个**公网地址**和「复制公网地址」按钮。

常用参数：

| 参数 | 说明 |
|---|---|
| `-Stop` | 关闭内网穿透（游戏继续玩，退回局域网模式） |
| `-Exe "C:\...\HeroBattle-2.0.0-portable.exe"` | 手动指定便携版 / 安装版 exe |
| `-Cpolar "C:\...\cpolar.exe"` | 手动指定 cpolar.exe |

示例：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1 -Stop
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop-tunnel.ps1 -Cpolar "C:\Program Files\cpolar\cpolar.exe"
```

## 不通过脚本：用启动参数开启

给桌面版加 `--tunnel` 启动（或设置环境变量 `HEROBATTLE_TUNNEL=1`），应用会自己查找 cpolar 并启动隧道，公网地址直接显示在大厅：

```powershell
Start-Process -FilePath '.\HeroBattle-2.0.0-portable.exe' -ArgumentList '--tunnel'
```

如果游戏窗口已经开着，再执行一次带 `--tunnel` 的启动命令也会通知已运行的窗口开启穿透（桌面版是单实例，第二次启动只会聚焦已有窗口）。

## 关闭穿透

- **关闭游戏窗口**：会一并结束 cpolar 子进程；
- 或者执行 `desktop-tunnel.cmd -Stop`：只关穿透，游戏继续玩。

## 常见问题

- **大厅一直显示「局域网联机 · 连接同一 Wi-Fi 或热点」**：大厅每 15 秒请求一次 `/api/info`，稍等一下或重新进大厅；以脚本打印的公网地址为准。
- **提示「未找到 cpolar.exe」**：按「一次性准备」第 1 步安装，或用 `-Cpolar` 指定路径。
- **提示超时 / cpolar 已退出**：多数是 authtoken 没配置或本机网络访问不了 cpolar 服务；配好后重试。
- **免费版限制**：1Mbps 带宽、随机域名每次启动都变（24 小时内变化）；回合制对战够用。需要固定域名请用 cpolar 付费版。
- **端口每次启动都不一样**：桌面版监听随机空闲端口，配套脚本通过 `%APPDATA%\HeroBattle\runtime.json`（含 `port`、`pid`）找到它，不需要手填端口。
- **防火墙**：首次启动桌面版若弹出 Windows 防火墙提示，请勾选「专用网络 + 公用网络」并允许，否则局域网设备连不上。

## 打包与分发

- `HeroBattle-*-setup.exe` 安装包：会把 `desktop-tunnel.ps1`、`desktop-tunnel.cmd`、`install-cpolar.ps1`、`install-cpolar.cmd`、`DESKTOP_TUNNEL.md` 复制到安装目录（与 `英雄对决.exe` 同级）。
- 便携版 `HeroBattle-*-portable.exe`：分发时把便携版 exe 与 `desktop-tunnel.cmd`、`desktop-tunnel.ps1`（以及 `install-cpolar.ps1` / `.cmd`）放在同一个文件夹即可。

## 安全说明

- `POST /api/tunnel` 只接受本机（`127.0.0.1` / `::1`）请求，局域网或公网玩家不能远程开关穿透。
- cpolar 的原始输出只在应用内存里解析公网地址，不写日志、不打印 authtoken。
- 内网穿透会把你的本机游戏地址临时暴露到一个随机公网地址上（有人知道地址即可访问），对局结束关闭游戏或 `-Stop` 即可停止。
