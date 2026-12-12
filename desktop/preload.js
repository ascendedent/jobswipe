'use strict';
// What the page can't do itself: the system folder picker, and updating the app.
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('jobswipe', {
  pickFolder: current => ipcRenderer.invoke('pick-folder', current),
  updateState: () => ipcRenderer.invoke('update-state'),
  checkUpdate: () => ipcRenderer.invoke('update-check'),
  installUpdate: () => ipcRenderer.invoke('update-install'),
  onUpdate: cb => ipcRenderer.on('update', (e, state) => cb(state)),
  changelog: () => ipcRenderer.invoke('changelog'),
  onShowChangelog: cb => ipcRenderer.on('show-changelog', () => cb()),
});
