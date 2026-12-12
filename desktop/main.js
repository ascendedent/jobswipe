'use strict';
// JobSwipe desktop app: runs the Python engine (tailor.py serve) on 127.0.0.1:8731, shows its UI,
// and stays in the tray so the Chrome extension can hand it jobs while the window is closed.
const { app, BrowserWindow, Tray, Menu, Notification, dialog, shell, nativeImage, ipcMain } = require('electron');
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const os = require('os');

const PORT = 8731;
const APP_URL = `http://127.0.0.1:${PORT}`;
const START_HIDDEN = process.argv.includes('--hidden');

let win = null, tray = null, engine = null, quitting = false, ready = false;

if (!app.requestSingleInstanceLock()) app.quit();
else app.on('second-instance', () => showWindow());

const icon = () => nativeImage.createFromPath(path.join(__dirname, 'build', 'icon.png'));
const engineDir = () => (app.isPackaged ? path.join(process.resourcesPath, 'engine') : path.join(__dirname, '..'));

async function api(p) {
  const r = await fetch(APP_URL + p, { signal: AbortSignal.timeout(3000) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
const engineUp = () => api('/info').then(d => d.app === 'jobswipe', () => false);
const portTaken = () => fetch(APP_URL, { signal: AbortSignal.timeout(2000) }).then(() => true, () => false);

// Where people's tools live, since an app started from the Dock, Start menu or launcher gets a bare PATH.
function toolPath() {
  const home = os.homedir(), win = process.platform === 'win32';
  const extra = win
    ? [path.join(process.env.APPDATA || '', 'npm'), path.join(home, '.local', 'bin'), path.join(process.env.LOCALAPPDATA || '', 'Programs', 'claude')]
    : [path.join(home, '.local', 'bin'), path.join(home, '.npm-global', 'bin'), '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin'];
  return [...extra, process.env.PATH || ''].join(path.delimiter);
}

// A Python 3.10+ to run the engine: Homebrew or python.org on a Mac, the py launcher on Windows.
function findPython(env) {
  const tries = process.platform === 'win32'
    ? [['py', ['-3']], ['python', []], ['python3', []]]
    : [['/opt/homebrew/bin/python3', []], ['/usr/local/bin/python3', []], ['python3', []], ['/usr/bin/python3', []]];
  for (const [cmd, pre] of tries) {
    const r = spawnSync(cmd, [...pre, '-c', 'import sys; print(sys.version_info >= (3, 10))'], { env, encoding: 'utf8', timeout: 15000, windowsHide: true });
    if (r.status === 0 && r.stdout.trim() === 'True') return [cmd, pre];
  }
  return null;
}

// Start the engine unless one is already running (e.g. `python3 tailor.py serve` in a terminal).
async function startEngine() {
  if (await engineUp()) return;
  if (await portTaken()) throw new Error(`Another program is using port ${PORT}, which JobSwipe and its Chrome extension need. Close that program and open JobSwipe again.`);
  const env = { ...process.env, PATH: toolPath(), PYTHONUTF8: '1' };  // UTF-8 everywhere, also on Windows
  const py = findPython(env);
  if (!py) {
    const { response } = await dialog.showMessageBox({ type: 'error', buttons: ['Get Python', 'Close'], defaultId: 0,
      message: 'JobSwipe needs Python 3.10 or newer.', detail: 'Install it from python.org (on Windows, tick "Add python.exe to PATH"), then open JobSwipe again.' });
    if (response === 0) await shell.openExternal('https://www.python.org/downloads/');
    throw Object.assign(new Error('Python 3.10 or newer was not found.'), { shown: true });
  }
  const log = fs.openSync(path.join(app.getPath('userData'), 'engine.log'), 'a');
  engine = spawn(py[0], [...py[1], path.join(engineDir(), 'tailor.py'), 'serve', '--port', String(PORT)],
    { env, stdio: ['ignore', log, log], windowsHide: true });
  engine.on('exit', code => {
    engine = null;
    if (ready && !quitting) dialog.showErrorBox('JobSwipe stopped',
      `The engine exited (code ${code}). Details: ${path.join(app.getPath('userData'), 'engine.log')}`);
  });
  for (let i = 0; i < 60; i++) {
    if (await engineUp()) { ready = true; return; }
    if (!engine) break;
    await new Promise(r => setTimeout(r, 250));
  }
  throw new Error(`The engine didn't start. Details: ${path.join(app.getPath('userData'), 'engine.log')}`);
}

function showWindow() {
  if (!win || win.isDestroyed()) return createWindow();
  win.show(); win.focus();
}

function createWindow() {
  win = new BrowserWindow({
    width: 900, height: 940, minWidth: 560, minHeight: 600, title: 'JobSwipe', icon: icon(),
    backgroundColor: '#fffdf6', show: !START_HIDDEN,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, preload: path.join(__dirname, 'preload.js') },
  });
  win.removeMenu();
  win.loadURL(APP_URL);
  // PDFs and outside links open in the normal browser/viewer; the window only shows the app.
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!url.startsWith(APP_URL)) { e.preventDefault(); shell.openExternal(url); } });
  win.on('close', e => { if (!quitting) { e.preventDefault(); win.hide(); } });
}

// Folder picker for the output folder setting; only answers our own window showing the app's page.
ipcMain.handle('pick-folder', async (e, current) => {
  if (!win || e.sender !== win.webContents || !e.senderFrame.url.startsWith(APP_URL)) return null;
  const r = await dialog.showOpenDialog(win, { title: 'Choose where JobSwipe saves finished resumes',
    defaultPath: typeof current === 'string' && current ? current : os.homedir(), properties: ['openDirectory', 'createDirectory'] });
  return r.canceled ? null : r.filePaths[0];
});

// ---- start at login (same approach as Vid-Swipe) ----
const autostartFile = () => path.join(os.homedir(), '.config', 'autostart', 'jobswipe.desktop');
const autostartOn = () => process.platform === 'linux' ? fs.existsSync(autostartFile()) : app.getLoginItemSettings().openAtLogin;
function setAutostart(on) {
  if (process.platform !== 'linux') return app.setLoginItemSettings({ openAtLogin: on, args: ['--hidden'] });
  if (!on) return fs.rmSync(autostartFile(), { force: true });
  fs.mkdirSync(path.dirname(autostartFile()), { recursive: true });
  fs.writeFileSync(autostartFile(), ['[Desktop Entry]', 'Name=JobSwipe',
    `Exec=${process.env.APPIMAGE || process.execPath} --hidden`, 'Terminal=false', 'Type=Application',
    'Icon=jobswipe', 'Comment=Start JobSwipe in the tray so the Chrome extension can reach it', ''].join('\n'));
}
function initAutostart() {  // first packaged run: start at login, then respect the tray toggle
  const marker = path.join(app.getPath('userData'), '.autostart-initialized');
  if (!app.isPackaged || fs.existsSync(marker)) return;
  try { setAutostart(true); fs.writeFileSync(marker, '1'); } catch {}
}

function createTray() {
  tray = new Tray(process.platform === 'darwin' ? icon().resize({ height: 18 }) : icon().resize({ height: 32 }));
  tray.setToolTip('JobSwipe');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open JobSwipe', click: () => showWindow() },
    { label: 'Open results folder', click: () => api('/info').then(d => shell.openPath(d.runs)).catch(() => {}) },
    { label: 'Start at login', type: 'checkbox', checked: autostartOn(), click: item => setAutostart(item.checked) },
    { type: 'separator' },
    { label: 'Quit', click: () => quit() },
  ]));
  tray.on('click', () => showWindow());
}

async function quit() {
  if (engine) {
    const running = await api('/status').then(r => r.filter(j => !j.done).length, () => 0);
    if (running) {
      const { response } = await dialog.showMessageBox({ type: 'warning', buttons: ['Keep running', 'Quit anyway'],
        defaultId: 0, cancelId: 0, message: `${running} resume${running > 1 ? 's are' : ' is'} still being tailored.`,
        detail: 'Quitting stops them. Their partial work stays in the _in-progress folder.' });
      if (response === 0) return;
    }
  }
  quitting = true;
  app.quit();
}

// Tell the user when a resume is ready, even with the window hidden (jobs from Chrome finish in the background).
const seen = new Set();
let primed = false;
async function watchJobs() {
  try {
    for (const j of await api('/status')) {
      if (!j.done || seen.has(j.id)) continue;
      seen.add(j.id);
      if (!primed || !Notification.isSupported()) continue;
      const n = new Notification({ icon: icon(), title: j.error ? 'Tailoring failed' : 'Resume ready',
        body: j.error ? `${j.label}: ${j.error}` : (j.dir || '').split('/').slice(-2).join(' / ') });
      n.on('click', () => (j.dir ? shell.openPath(j.dir) : showWindow()));
      n.show();
    }
    primed = true;
  } catch {}
  setTimeout(watchJobs, 4000);
}

function stopEngine() {
  if (!engine) return;
  // On Windows the py launcher's Python child survives a plain kill, so end the whole tree.
  if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(engine.pid), '/T', '/F'], { windowsHide: true });
  else engine.kill('SIGTERM');
}
app.on('before-quit', () => { quitting = true; stopEngine(); });
app.on('window-all-closed', e => e.preventDefault?.());

app.whenReady().then(async () => {
  try { await startEngine(); }
  catch (e) { if (!e.shown) dialog.showErrorBox('JobSwipe', e.message); quitting = true; return app.quit(); }
  createTray();
  createWindow();
  initAutostart();
  watchJobs();
});
