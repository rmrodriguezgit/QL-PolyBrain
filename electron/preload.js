const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('polybrain', {
  send: (msg) => ipcRenderer.send('cmd', msg),
  onMessage: (cb) => ipcRenderer.on('backend', (_e, msg) => cb(msg)),
});
