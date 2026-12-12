'use strict';
// The one thing the page can't do itself: open the system folder picker.
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('jobswipe', { pickFolder: current => ipcRenderer.invoke('pick-folder', current) });
