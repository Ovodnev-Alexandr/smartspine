const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('overlayAPI', {
  onData: (cb) => ipcRenderer.on('overlay-data', (e, data) => cb(data)),
  close: () => ipcRenderer.send('overlay-close'),
  snooze: () => ipcRenderer.send('overlay-snooze'),
});
