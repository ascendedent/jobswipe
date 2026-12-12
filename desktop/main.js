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
  const env = { ...process.env, PATH: toolPath(), PYTHONUTF8: '1', JOBSWIPE_VERSION: app.getVersion() };  // UTF-8 everywhere, also on Windows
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
  win.loadURL(APP_URL);
  // PDFs and outside links open in the normal browser/viewer; the window only shows the app.
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!url.startsWith(APP_URL)) { e.preventDefault(); shell.openExternal(url); } });
  win.on('close', e => { if (!quitting) { e.preventDefault(); win.hide(); } });
}

// The page's IPC calls only count from our own window showing the app's page.
const fromApp = e => win && e.sender === win.webContents && e.senderFrame.url.startsWith(APP_URL);

// Folder picker for the output folder setting.
ipcMain.handle('pick-folder', async (e, current) => {
  if (!fromApp(e)) return null;
  const r = await dialog.showOpenDialog(win, { title: 'Choose where JobSwipe saves finished resumes',
    defaultPath: typeof current === 'string' && current ? current : os.homedir(), properties: ['openDirectory', 'createDirectory'] });
  return r.canceled ? null : r.filePaths[0];
});

// ---- updates: GitHub's latest release, then the installer that matches how this copy was installed ----
const REPO = 'ascendedent/jobswipe';
let update = null, updating = false;  // update: { version, url, notes } when a newer release exists
const newer = (a, b) => {
  const [x, y] = [a, b].map(v => v.split('.').map(n => parseInt(n, 10) || 0));
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};
function installerName() {  // the fixed names every release also carries (see .github/workflows/build.yml)
  if (process.platform === 'win32') return process.env.PORTABLE_EXECUTABLE_FILE ? 'JobSwipe-windows-portable.exe' : 'JobSwipe-windows-setup.exe';
  if (process.platform === 'darwin') return process.arch === 'arm64' ? 'JobSwipe-mac-arm64.dmg' : 'JobSwipe-mac-intel.dmg';
  return process.env.APPIMAGE ? 'JobSwipe-linux.AppImage' : 'JobSwipe-linux.rpm';
}
const updateState = () => ({ version: app.getVersion(), update, updating });
function updateChanged() {
  createTray();
  if (win && !win.isDestroyed()) win.webContents.send('update', updateState());
}
async function checkUpdate(manual = false) {
  try {
    const r = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`,
      { headers: { Accept: 'application/vnd.github+json' }, signal: AbortSignal.timeout(15000) });
    if (!r.ok) throw new Error(r.status === 404 ? 'No public release found.' : `GitHub answered ${r.status}.`);
    const rel = await r.json();
    const version = String(rel.tag_name || '').replace(/^v/, '');
    const asset = (rel.assets || []).find(a => a.name === installerName());
    const was = update?.version;
    update = newer(version, app.getVersion()) && asset ? { version, url: asset.browser_download_url, notes: rel.html_url } : null;
    if (update) {  // the newest CHANGELOG.md, so people can read every change before they update
      const log = (rel.assets || []).find(a => a.name === 'CHANGELOG.md');
      update.changelog = log ? await fetch(log.browser_download_url, { signal: AbortSignal.timeout(15000) })
        .then(r => (r.ok ? r.text() : ''), () => '') : '';
      update.changelog ||= `## ${version}\n${rel.body || ''}`;
    }
    if (update && update.version !== was && !manual && Notification.isSupported()) {
      const n = new Notification({ icon: icon(), title: `JobSwipe ${update.version} is available`, body: 'Open JobSwipe and click Update now.' });
      n.on('click', () => showWindow());  // installing is always a deliberate button press
      n.show();
    }
    if (manual && !update) dialog.showMessageBox({ message: `JobSwipe ${app.getVersion()} is the newest version.` });
  } catch (e) {
    if (manual) dialog.showMessageBox({ type: 'warning', message: "Couldn't check for updates.", detail: e.message });
  }
  updateChanged();
  return updateState();
}
async function download(url, file) {
  const r = await fetch(url, { signal: AbortSignal.timeout(15 * 60_000) });
  if (!r.ok) throw new Error(`Download failed: HTTP ${r.status}`);
  const part = file + '.part';
  fs.writeFileSync(part, Buffer.from(await r.arrayBuffer()));
  fs.renameSync(part, file);
}
const run = (cmd, args) => new Promise(ok => spawn(cmd, args, { stdio: 'ignore' }).on('exit', code => ok(code)).on('error', () => ok(-1)));
async function installUpdate() {
  if (!update || updating) return;
  const running = await api('/status').then(r => r.filter(j => !j.done).length, () => 0);
  if (running) return dialog.showMessageBox({ type: 'info', message: 'Update after your running jobs finish.',
    detail: `${running} resume${running > 1 ? 's are' : ' is'} still being tailored; updating restarts JobSwipe.` });
  updating = true; updateChanged();
  try {
    const name = installerName();
    const file = path.join(process.env.APPIMAGE ? path.dirname(process.env.APPIMAGE) : app.getPath('downloads'),
      process.env.APPIMAGE ? '.JobSwipe-update.AppImage' : name);
    await download(update.url, file);
    if (process.platform === 'win32' && !process.env.PORTABLE_EXECUTABLE_FILE) {
      spawn(file, [], { detached: true, stdio: 'ignore' }).unref();  // the installer replaces this copy and starts the new one
    } else if (process.platform === 'win32') {
      shell.showItemInFolder(file);
      await dialog.showMessageBox({ message: `JobSwipe ${update.version} is in your Downloads folder.`, detail: 'Use that file from now on; you can delete the old one.' });
    } else if (process.platform === 'darwin') {
      shell.openPath(file);
      await dialog.showMessageBox({ message: `Drag JobSwipe into Applications and choose Replace.`, detail: 'JobSwipe quits now so the old copy can be replaced. Open it again afterwards.' });
    } else if (process.env.APPIMAGE) {
      fs.chmodSync(file, 0o755);
      fs.renameSync(file, process.env.APPIMAGE);
      app.relaunch({ execPath: process.env.APPIMAGE, args: [] });
    } else {  // rpm: the system asks for the password, then JobSwipe restarts on the new version
      if (await run('pkexec', ['rpm', '-U', file]) !== 0) {
        shell.showItemInFolder(file);
        throw new Error(`Install it from a terminal: sudo dnf install "${file}"`);
      }
      app.relaunch();
    }
    quitting = true;
    app.quit();
  } catch (e) {
    updating = false; updateChanged();
    dialog.showMessageBox({ type: 'warning', message: "The update didn't finish.", detail: e.message });
  }
}
// ---- What's new, About, and the menu bar ----
const changelog = () => { try { return fs.readFileSync(path.join(engineDir(), 'CHANGELOG.md'), 'utf8'); } catch { return ''; } };
function toPage(channel) {  // after the window has loaded the app's page
  showWindow();
  const wc = win.webContents;
  if (wc.isLoading()) wc.once('did-finish-load', () => wc.send(channel)); else wc.send(channel);
}
const showChangelog = () => toPage('show-changelog');
const openResults = () => api('/info').then(d => shell.openPath(d.runs)).catch(() => {});
async function showAbout() {
  const { response } = await dialog.showMessageBox({ title: 'About JobSwipe', icon: icon(), message: `JobSwipe ${app.getVersion()}`,
    detail: "Tailors your resume to the job you're looking at.\n\n© 2026 Ascended Entertainment\n"
      + `Free software under the GNU General Public License v3.0.\n\nElectron ${process.versions.electron}`,
    buttons: ['OK', "What's new", 'Source code'], defaultId: 0, cancelId: 0 });
  if (response === 1) showChangelog();
  if (response === 2) shell.openExternal(`https://github.com/${REPO}`);
}
function createMenu() {
  const mac = process.platform === 'darwin';
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(mac ? [{ label: app.name, submenu: [{ label: 'About JobSwipe', click: () => showAbout() },
      { label: 'Check for updates…', click: () => checkUpdate(true) }, { type: 'separator' },
      { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' },
      { label: 'Quit JobSwipe', accelerator: 'Cmd+Q', click: () => quit() }] }] : []),
    { label: 'File', submenu: [{ label: 'Open results folder', click: openResults }, { type: 'separator' },
      mac ? { role: 'close' } : { label: 'Quit', accelerator: 'Ctrl+Q', click: () => quit() }] },
    { role: 'editMenu' },
    { role: 'help', submenu: [
      { label: "What's new", click: showChangelog },
      { label: 'Check for updates…', click: () => checkUpdate(true) },
      { label: 'Source code', click: () => shell.openExternal(`https://github.com/${REPO}`) },
      ...(mac ? [] : [{ type: 'separator' }, { label: 'About JobSwipe', click: () => showAbout() }])] },
  ]));
}
ipcMain.handle('changelog', e => (fromApp(e) ? { installed: changelog(), ...updateState() } : null));

ipcMain.handle('update-state', e => (fromApp(e) ? updateState() : null));
ipcMain.handle('update-check', e => (fromApp(e) ? checkUpdate(true) : null));
ipcMain.handle('update-install', e => (fromApp(e) ? installUpdate() : null));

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
  tray ??= new Tray(process.platform === 'darwin' ? icon().resize({ height: 18 }) : icon().resize({ height: 32 }));
  tray.setToolTip('JobSwipe');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open JobSwipe', click: () => showWindow() },
    { label: 'Open results folder', click: openResults },
    { label: "What's new", click: showChangelog },
    { label: 'About JobSwipe', click: () => showAbout() },
    { label: 'Start at login', type: 'checkbox', checked: autostartOn(), click: item => setAutostart(item.checked) },
    update ? { label: updating ? 'Updating…' : `Update to ${update.version}`, enabled: !updating, click: () => installUpdate() }
      : { label: 'Check for updates', click: () => checkUpdate(true) },
    { type: 'separator' },
    { label: 'Quit', click: () => quit() },
  ]));
  if (!tray.listenerCount('click')) tray.on('click', () => showWindow());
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
  createMenu();
  createTray();
  createWindow();
  initAutostart();
  watchJobs();
  if (app.isPackaged) { setTimeout(checkUpdate, 15_000); setInterval(checkUpdate, 6 * 3600_000); }
});
