// electron/main.mjs - 英雄对决 桌面版主进程
// 启动内嵌 HTTP 服务（复用 server.mjs，监听 0.0.0.0 以便局域网直连），再用应用窗口加载本机地址。
// 可选内网穿透：启动参数 --tunnel 或环境变量 HEROBATTLE_TUNNEL=1 时自动启动 cpolar 隧道；
// 已在运行的窗口也可以由本机配套脚本通过 POST /api/tunnel 开启/关闭隧道。
import { app, BrowserWindow, Menu, shell, dialog } from 'electron';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = path.resolve(__dirname, '..');

app.setName('HeroBattle');
if (process.platform === 'win32') app.setAppUserModelId('com.zwj.herobattle');

// 存档与素材目录：写入用户数据目录（安装目录只读也能正常存档）
const USER_DATA = app.getPath('userData');
const dataDir = path.join(USER_DATA, 'data');
fs.mkdirSync(dataDir, { recursive: true });
process.env.HEROBATTLE_DATA_DIR = dataDir;

// 运行信息文件：供 desktop-tunnel 配套脚本找到本次启动的随机端口
const RUNTIME_FILE = path.join(USER_DATA, 'runtime.json');

let server = null;
let mainWindow = null;
let serverModule = null;
let runtimePort = null;

function wantsTunnel(argv = process.argv) {
  return argv.includes('--tunnel') || process.env.HEROBATTLE_TUNNEL === '1';
}

function writeRuntimeFile() {
  if (!runtimePort) return;
  try {
    fs.writeFileSync(
      RUNTIME_FILE,
      JSON.stringify({ port: runtimePort, pid: process.pid, startedAt: new Date().toISOString() }),
      'utf8',
    );
  } catch {
    /* ignore */
  }
}

function removeRuntimeFile() {
  try {
    if (!fs.existsSync(RUNTIME_FILE)) return;
    const data = JSON.parse(fs.readFileSync(RUNTIME_FILE, 'utf8'));
    if (!data || data.pid === process.pid) fs.unlinkSync(RUNTIME_FILE);
  } catch {
    /* ignore */
  }
}

/** 查找 cpolar.exe：环境变量 → 程序所在目录 tools\cpolar → resources → 通用查找顺序 */
function findCpolar() {
  const exeDir = path.dirname(app.getPath('exe'));
  const explicit = [
    process.env.CPOLAR_PATH,
    path.join(exeDir, 'tools', 'cpolar', 'cpolar.exe'),
    path.join(process.resourcesPath || '', 'tools', 'cpolar', 'cpolar.exe'),
  ].filter(Boolean);
  for (const p of explicit) {
    if (fs.existsSync(p)) return p;
  }
  return serverModule?.resolveCpolarPath ? serverModule.resolveCpolarPath(null) : null;
}

async function enableTunnel() {
  if (!server || !serverModule || !runtimePort) return;
  const exe = findCpolar();
  if (!exe || !fs.existsSync(exe)) {
    console.warn('[桌面版] 未找到 cpolar.exe，跳过内网穿透（局域网直连不受影响）');
    return;
  }
  try {
    await serverModule.startCpolar(exe, runtimePort);
  } catch (e) {
    console.warn('[桌面版] 启动 cpolar 失败：', e?.message || e);
  }
}

async function boot() {
  serverModule = await import('../server.mjs');
  const { createHeroServer, runtime } = serverModule;
  // 单机版不启动后台自对弈（不产生训练日志、不占 CPU）
  server = createHeroServer({ selfplay: null });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '0.0.0.0', resolve);
  });
  runtimePort = server.address().port;
  runtime.port = runtimePort;
  writeRuntimeFile();
  return runtimePort;
}

function createWindow(port) {
  const iconPath = path.join(PROJECT_ROOT, 'favicon.ico');
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 960,
    minHeight: 620,
    title: '英雄对决',
    backgroundColor: '#0f0d0b',
    autoHideMenuBar: true,
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
    },
  });
  mainWindow.loadURL(`http://127.0.0.1:${port}/`);

  // 外部链接用系统浏览器打开
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  return mainWindow;
}

// 单实例：再次启动时聚焦已有窗口（带 --tunnel 则开启穿透），避免多个后台服务
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', (_event, argv) => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
    if (wantsTunnel(argv)) enableTunnel();
  });

  app.whenReady().then(async () => {
    Menu.setApplicationMenu(null);
    try {
      const port = await boot();
      createWindow(port);
      if (wantsTunnel()) enableTunnel();
    } catch (e) {
      dialog.showErrorBox('英雄对决 启动失败', `无法启动本机服务：${e?.message || e}`);
      app.quit();
    }
  });

  app.on('window-all-closed', () => {
    app.quit();
  });

  app.on('before-quit', () => {
    try {
      serverModule?.stopCpolar?.();
    } catch {
      /* ignore */
    }
    try {
      server?.close();
    } catch {
      /* ignore */
    }
    removeRuntimeFile();
  });
}
