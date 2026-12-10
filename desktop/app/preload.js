const { contextBridge, ipcRenderer } = require('electron');

const assetArg = process.argv.find(a => a.startsWith('--asset-base='));

contextBridge.exposeInMainWorld('smartSpine', {
  isDesktop: true,
  assetBase: assetArg ? assetArg.slice('--asset-base='.length) : '',
  showAlert: (title, sub) => ipcRenderer.send('posture-alert', { title, sub }),
  hideAlert: () => ipcRenderer.send('posture-ok'),
  getAutostart: () => ipcRenderer.invoke('get-autostart'),
  setAutostart: (value) => ipcRenderer.invoke('set-autostart', value),
  hideWindow: () => ipcRenderer.send('hide-window'),
  toggleMaximize: () => ipcRenderer.send('toggle-maximize'),
  quit: () => ipcRenderer.send('quit-app'),
  onSnooze: (cb) => ipcRenderer.on('snooze', (e, ms) => cb(ms)),
  onAutostartChanged: (cb) => ipcRenderer.on('autostart-changed', (e, value) => cb(value)),
  onMonitorPause: (cb) => ipcRenderer.on('monitor-pause', () => cb()),
  onMonitorResume: (cb) => ipcRenderer.on('monitor-resume', () => cb()),
  onUiHidden: (cb) => ipcRenderer.on('ui-hidden', () => cb()),
  onUiShown: (cb) => ipcRenderer.on('ui-shown', () => cb()),
});
