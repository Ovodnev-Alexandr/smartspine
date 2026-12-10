const { app, BrowserWindow, Tray, Menu, ipcMain, nativeImage, screen, session, shell, powerMonitor } = require('electron');
const path = require('path');
const http = require('http');
const fs = require('fs');

const APP_DIR = __dirname;
const ICON = path.join(APP_DIR, 'icon.ico');
const START_HIDDEN = process.argv.includes('--hidden');
const SELFTEST = process.argv.includes('--selftest');
const METRICS_LOG = process.argv.includes('--metrics-log');

let mainWindow = null;
let overlayWin = null;
let tray = null;
let quitting = false;
let alertHideTimer = null;
let overlayFreeTimer = null;
let overlayCreating = null;
let trayIconOk = false;
let vendorServer = null;
let assetBase = '';

app.setName('SmartSpine');
app.setAppUserModelId('SmartSpine');

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => showMain());
  app.whenReady().then(init);
}

function startVendorServer() {
  return new Promise((resolve) => {
    const vendorRoot = path.join(APP_DIR, 'vendor');
    const mime = {
      '.js': 'text/javascript; charset=utf-8',
      '.wasm': 'application/wasm',
      '.task': 'application/octet-stream',
      '.json': 'application/json',
      '.png': 'image/png',
      '.jpg': 'image/jpeg',
    };
    vendorServer = http.createServer((req, res) => {
      try {
        const rel = decodeURIComponent((req.url || '/').split('?')[0]);
        const file = path.normalize(path.join(APP_DIR, rel));
        if (!file.startsWith(vendorRoot + path.sep)) {
          res.writeHead(403);
          res.end();
          return;
        }
        fs.readFile(file, (err, data) => {
          if (err) {
            res.writeHead(404);
            res.end();
            return;
          }
          res.writeHead(200, {
            'Content-Type': mime[path.extname(file).toLowerCase()] || 'application/octet-stream',
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'public, max-age=86400',
          });
          res.end(data);
        });
      } catch (e) {
        res.writeHead(400);
        res.end();
      }
    });
    vendorServer.on('error', () => {
      assetBase = '';
      resolve();
    });
    vendorServer.listen(0, '127.0.0.1', () => {
      assetBase = 'http://127.0.0.1:' + vendorServer.address().port + '/vendor';
      resolve();
    });
  });
}

async function init() {
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((wc, permission, callback) => {
    callback(permission === 'media');
  });
  ses.setPermissionCheckHandler((wc, permission) => permission === 'media');

  if (process.argv.includes('--enable-autostart')) {
    setAutostart(true);
    quitting = true;
    app.quit();
    return;
  }
  if (process.argv.includes('--disable-autostart')) {
    setAutostart(false);
    quitting = true;
    app.quit();
    return;
  }

  await startVendorServer();
  createMainWindow();
  createTray();
  refreshTray();
  if (METRICS_LOG) startMetricsLog();

  powerMonitor.on('lock-screen', () => {
    if (mainWindow) mainWindow.webContents.send('monitor-pause');
  });
  powerMonitor.on('unlock-screen', () => {
    if (mainWindow) mainWindow.webContents.send('monitor-resume');
  });
  powerMonitor.on('suspend', () => {
    if (mainWindow) mainWindow.webContents.send('monitor-pause');
  });
  powerMonitor.on('resume', () => {
    if (mainWindow) mainWindow.webContents.send('monitor-resume');
  });

  if (SELFTEST) setTimeout(runSelftest, 1500);
}

function startMetricsLog() {
  const file = path.join(APP_DIR, 'metrics-log.jsonl');
  try { fs.writeFileSync(file, ''); } catch (e) {}
  setInterval(async () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    try {
      const sample = await mainWindow.webContents.executeJavaScript(`(() => {
        const el = document.getElementById('score-val');
        const raw = (window.__ssScoreFn && window.__ssMetrics && window.__ssBase)
          ? window.__ssScoreFn(window.__ssBase, window.__ssMetrics).score : null;
        return {
          t: Date.now(),
          mode: window.__ssMode || null,
          frame: window.__ssFrame || null,
          score: (typeof window.__ssScore === 'number') ? window.__ssScore : null,
          raw: raw,
          shown: el ? el.textContent : null,
          m: window.__ssMetrics || null,
          b: window.__ssBase || null
        };
      })()`);
      fs.appendFileSync(file, JSON.stringify(sample) + '\n');
    } catch (e) {}
  }, 400);
}

async function runSelftest() {
  const fs = require('fs');
  const out = { ok: false };
  const errs = [];
  mainWindow.webContents.on('console-message', (e, level, message) => {
    const isDetails = level && typeof level === 'object';
    const lvl = isDetails ? level.level : level;
    const msg = isDetails ? level.message : message;
    if (lvl === 'error' || lvl === 3) errs.push(String(msg).slice(0, 300));
  });
  try {
    await new Promise(r => setTimeout(r, 6000));
    out.info = await mainWindow.webContents.executeJavaScript(`(() => {
      const logo = document.querySelector('.brand-logo');
      const st = document.querySelector('.safety-modal-text');
      return {
        title: document.title,
        bridge: !!window.smartSpine,
        logoLoaded: logo && logo.naturalWidth,
        hasPip: !!document.getElementById('pip'),
        safetyLen: st ? st.textContent.length : 0,
        safetyLinks: st ? st.querySelectorAll('a').length : 0,
        autostartRow: !!document.getElementById('toggle-autostart'),
        autostartChecked: !!document.getElementById('toggle-autostart')?.checked,
        photos: [...document.images].filter(i => i.src.startsWith('data:image/jpeg')).length,
        alertPos: getComputedStyle(document.getElementById('posture-alert')).position
      };
    })()`);

    // Проверяем, что локальные MediaPipe и модель позы загрузились
    let pose = 'none';
    for (let i = 0; i < 20; i++) {
      pose = await mainWindow.webContents.executeJavaScript('window.__ssPose || "none"').catch(() => 'error');
      if (pose !== 'none' && pose !== 'loading') break;
      await new Promise(r => setTimeout(r, 500));
    }
    out.pose = pose;

    // Диагностика камеры и распознавания
    await new Promise(r => setTimeout(r, 3000));
    out.diag = await mainWindow.webContents.executeJavaScript(`(() => {
      const v = document.getElementById('camera-feed');
      const st = v && v.srcObject;
      return {
        mode: window.__ssMode || null,
        frame: window.__ssFrame || null,
        camError: window.__ssCamError || null,
        poseError: window.__ssPoseError || null,
        score: (typeof window.__ssScore === 'number') ? window.__ssScore : null,
        metrics: window.__ssMetrics || null,
        base: window.__ssBase || null,
        video: v ? {
          w: v.videoWidth, h: v.videoHeight, ready: v.readyState, paused: v.paused,
          tracks: st ? st.getVideoTracks().map(t => ({ state: t.readyState, label: t.label, settings: t.getSettings() })) : []
        } : null
      };
    })()`).catch(e => ({ error: String(e) }));
    out.errors = errs.slice(-8);

    // Проверка формул на искусственных позах: ровно / сутулость / только поднятый подбородок
    out.scoreCheck = await mainWindow.webContents.executeJavaScript(`(() => {
      if (!window.__ssScoreFn) return null;
      const b = Object.assign({ shz: -0.5, stretch: 1.1 }, window.__ssBase || { tilt: 175, neck: 0.7, hr: 0.41, shrug: 0.81, fwd: 0.7, side: 0.03, lean: 0.5, tz: -0.53 });
      const up = Object.assign({}, b);
      const sl = Object.assign({}, b, { neck: b.neck - 0.05, hr: b.hr + 0.08, shrug: b.shrug - 0.16, fwd: b.fwd + 0.14, tz: b.tz - 0.14, lean: b.lean + 6, shz: b.shz - 0.25, stretch: b.stretch - 0.2 });
      const chin = Object.assign({}, sl, { neck: b.neck + 0.01 });
      // Небольшая сутулость — индекс должен остаться высоким
      const mild = Object.assign({}, b, { neck: b.neck - 0.06, hr: b.hr + 0.02, shrug: b.shrug - 0.03, shz: b.shz - 0.05, stretch: b.stretch - 0.08 });
      // Сильная сутулость: округлена спина, голова опущена — индекс обязан упасть
      const strong = Object.assign({}, b, { neck: b.neck - 0.10, hr: b.hr + 0.06, shrug: b.shrug - 0.12, shz: b.shz - 0.25, stretch: b.stretch - 0.35 });
      const strongChin = Object.assign({}, strong, { neck: b.neck + 0.01 });
      return {
        upright: window.__ssScoreFn(b, up).score,
        slouch: window.__ssScoreFn(b, sl).score,
        chinUp: window.__ssScoreFn(b, chin).score,
        mild: window.__ssScoreFn(b, mild).score,
        strong: window.__ssScoreFn(b, strong).score,
        strongChinUp: window.__ssScoreFn(b, strongChin).score
      };
    })()`).catch(e => ({ error: String(e) }));

    const before = isAutostart();
    setAutostart(true);
    const afterOn = isAutostart();
    setAutostart(false);
    const afterOff = isAutostart();
    setAutostart(before);
    out.autostart = { before, afterOn, afterOff };
    out.trayIconOk = trayIconOk;

    const img = await mainWindow.webContents.capturePage();
    fs.writeFileSync(path.join(APP_DIR, 'selftest-main.png'), img.toPNG());

    await mainWindow.webContents.executeJavaScript("document.querySelector('.nav-item[data-tab=\"profile\"]').click()");
    await new Promise(r => setTimeout(r, 700));
    const imgProf = await mainWindow.webContents.capturePage();
    fs.writeFileSync(path.join(APP_DIR, 'selftest-profile.png'), imgProf.toPNG());
    await mainWindow.webContents.executeJavaScript("document.querySelector('.nav-item[data-tab=\"main\"]').click()");

    await showOverlay('Исправьте осанку', 'Вы сутулитесь · проверка');
    out.overlayAlwaysOnTop = !!(overlayWin && overlayWin.isAlwaysOnTop());
    await new Promise(r => setTimeout(r, 1400));
    const img2 = await overlayWin.webContents.capturePage();
    fs.writeFileSync(path.join(APP_DIR, 'selftest-overlay.png'), img2.toPNG());

    out.ok = true;
  } catch (e) {
    out.error = String(e);
  } finally {
    require('fs').writeFileSync(path.join(APP_DIR, 'selftest.json'), JSON.stringify(out, null, 2));
    quitting = true;
    app.quit();
  }
}

function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 470,
    height: 940,
    minWidth: 380,
    minHeight: 640,
    show: false,
    backgroundColor: '#dce6e0',
    icon: ICON,
    title: 'SmartSpine',
    autoHideMenuBar: true,
    maximizable: true,
    fullscreenable: true,
    webPreferences: {
      preload: path.join(APP_DIR, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
      additionalArguments: ['--asset-base=' + assetBase],
    },
  });

  mainWindow.setMenuBarVisibility(false);
  mainWindow.loadFile(path.join(APP_DIR, 'index.html'), process.argv.includes('--app') ? { query: { app: '1' } } : undefined);

  mainWindow.webContents.on('did-fail-load', (e, code, desc, url) => {
    console.error('[main] load failed', code, desc, url);
  });
  mainWindow.webContents.on('console-message', (e, levelOrDetails, message) => {
    const isDetails = levelOrDetails && typeof levelOrDetails === 'object';
    const level = isDetails ? levelOrDetails.level : levelOrDetails;
    const msg = isDetails ? levelOrDetails.message : message;
    if (level === 'error' || level === 3) console.error('[renderer]', msg);
  });

  mainWindow.once('ready-to-show', () => {
    if (!START_HIDDEN) { mainWindow.maximize(); mainWindow.show(); }
  });

  // Сообщаем странице, что окно скрыто: 3D-фон в трее не рисуем
  const notifyUi = (hidden) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send(hidden ? 'ui-hidden' : 'ui-shown');
    }
  };
  mainWindow.webContents.on('did-finish-load', () => {
    if (!mainWindow.isVisible()) notifyUi(true);
  });
  mainWindow.on('hide', () => notifyUi(true));
  mainWindow.on('minimize', () => notifyUi(true));
  mainWindow.on('show', () => notifyUi(false));
  mainWindow.on('restore', () => notifyUi(false));

  mainWindow.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.on('enter-full-screen', () => {
    mainWindow.setFullScreen(false);
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

function createOverlay() {
  const { workArea } = screen.getPrimaryDisplay();
  const h = Math.max(140, Math.round(workArea.height * 0.25));

  overlayWin = new BrowserWindow({
    width: workArea.width,
    height: h,
    x: workArea.x,
    y: workArea.y + workArea.height - h,
    frame: false,
    transparent: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    focusable: true,
    show: false,
    hasShadow: false,
    webPreferences: {
      preload: path.join(APP_DIR, 'overlay-preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  overlayWin.setAlwaysOnTop(true, 'screen-saver');
  overlayWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  overlayWin.loadFile(path.join(APP_DIR, 'overlay.html'));

  overlayWin.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      overlayWin.hide();
    }
  });

  overlayWin.on('closed', () => {
    overlayWin = null;
  });
}

// Оверлей создаём только когда он реально нужен — экономит ~100 МБ RAM
function ensureOverlay() {
  if (overlayWin) return Promise.resolve();
  if (!overlayCreating) {
    overlayCreating = new Promise((resolve) => {
      createOverlay();
      overlayWin.webContents.once('did-finish-load', () => {
        overlayCreating = null;
        resolve();
      });
    });
  }
  return overlayCreating;
}

function positionOverlay() {
  if (!overlayWin) return;
  const { workArea } = screen.getPrimaryDisplay();
  const h = Math.max(140, Math.round(workArea.height * 0.25));
  overlayWin.setBounds({
    x: workArea.x,
    y: workArea.y + workArea.height - h,
    width: workArea.width,
    height: h,
  });
}

function showMain() {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

async function showOverlay(title, sub) {
  await ensureOverlay();
  if (!overlayWin) return;
  clearTimeout(overlayFreeTimer);
  positionOverlay();
  overlayWin.webContents.send('overlay-data', { title: title || 'Исправьте осанку', sub: sub || '' });
  overlayWin.showInactive();
  overlayWin.setAlwaysOnTop(true, 'screen-saver');

  clearTimeout(alertHideTimer);
  alertHideTimer = setTimeout(hideOverlay, 20000);
}

function hideOverlay() {
  clearTimeout(alertHideTimer);
  if (overlayWin) overlayWin.hide();
  // Через минуту бездействия освобождаем память оверлея
  clearTimeout(overlayFreeTimer);
  overlayFreeTimer = setTimeout(() => {
    if (overlayWin) {
      overlayWin.destroy();
      overlayWin = null;
    }
  }, 60000);
}

function autostartArgs() {
  return [APP_DIR, '--hidden'];
}

function isAutostart() {
  try {
    return !!app.getLoginItemSettings({ path: process.execPath, args: autostartArgs() }).openAtLogin;
  } catch (e) {
    return false;
  }
}

function setAutostart(enabled) {
  try {
    app.setLoginItemSettings({ openAtLogin: !!enabled, path: process.execPath, args: autostartArgs() });
  } catch (e) {
    console.error('autostart error', e);
  }
  refreshTray();
  if (mainWindow) mainWindow.webContents.send('autostart-changed', isAutostart());
  return isAutostart();
}

function createTray() {
  let img = nativeImage.createFromPath(ICON);
  trayIconOk = !img.isEmpty();
  if (img.isEmpty()) img = nativeImage.createEmpty();
  else img = img.resize({ width: 16, height: 16 });
  tray = new Tray(img);
  tray.setToolTip('SmartSpine');
  tray.on('click', () => {
    if (mainWindow && mainWindow.isVisible() && mainWindow.isFocused()) mainWindow.hide();
    else showMain();
  });
}

function refreshTray() {
  if (!tray) return;
  const menu = Menu.buildFromTemplate([
    { label: 'Открыть SmartSpine', click: showMain, default: true },
    { type: 'separator' },
    { label: 'Тестовое предупреждение', click: () => showOverlay('Исправьте осанку', 'Вы сутулитесь · проверка уведомления') },
    { label: 'Скрыть предупреждение', click: hideOverlay },
    { type: 'separator' },
    { label: 'Автозапуск с Windows', type: 'checkbox', checked: isAutostart(), click: (item) => setAutostart(item.checked) },
    { label: 'Открыть папку приложения', click: () => shell.openPath(APP_DIR) },
    { type: 'separator' },
    { label: 'Выход', click: () => { quitting = true; app.quit(); } },
  ]);
  tray.setContextMenu(menu);
}

ipcMain.on('posture-alert', (e, payload) => {
  showOverlay(payload && payload.title, payload && payload.sub);
});

ipcMain.on('posture-ok', () => hideOverlay());
ipcMain.on('overlay-close', () => hideOverlay());

ipcMain.on('overlay-snooze', () => {
  hideOverlay();
  if (mainWindow) mainWindow.webContents.send('snooze', 15 * 60 * 1000);
});

ipcMain.handle('get-autostart', () => isAutostart());
ipcMain.handle('set-autostart', (e, value) => setAutostart(!!value));

ipcMain.on('toggle-maximize', () => { if (mainWindow) { if (mainWindow.isMaximized()) mainWindow.unmaximize(); else mainWindow.maximize(); } });
ipcMain.on('hide-window', () => {
  if (mainWindow) mainWindow.hide();
});
ipcMain.on('show-window', () => showMain());
ipcMain.on('quit-app', () => {
  quitting = true;
  app.quit();
});

app.on('before-quit', () => {
  quitting = true;
  if (vendorServer) {
    try { vendorServer.close(); } catch (e) {}
  }
});
app.on('window-all-closed', () => { /* живём в трее */ });
app.on('activate', () => showMain());
