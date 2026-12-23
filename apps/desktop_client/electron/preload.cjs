const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("orchestraDesktop", {
  isElectron: true,
  platform: process.platform,
  selectFolder: () => ipcRenderer.invoke("orchestra:select-folder"),
  toggleFloating: (expand) => ipcRenderer.invoke("orchestra:toggle-floating", expand),
  hideFloating: () => ipcRenderer.invoke("orchestra:hide-floating"),
  pushOverlays: (items) => ipcRenderer.invoke("orchestra:push-overlays", items),
  updateShortcuts: (shortcuts) => ipcRenderer.invoke("orchestra:update-shortcuts", shortcuts),
  setLoginItem: (openAtLogin) => ipcRenderer.invoke("orchestra:set-login-item", openAtLogin),
  onEstopHotkey: (cb) => ipcRenderer.on("orchestra:estop-hotkey", () => cb()),
  onRenderOverlays: (cb) => ipcRenderer.on("orchestra:render-overlays", (_evt, items) => cb(items)),
});
