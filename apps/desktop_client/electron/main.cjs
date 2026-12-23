const { app, BrowserWindow, dialog, globalShortcut, ipcMain, screen } = require("electron");
const path = require("path");

let mainWindow = null;
let floatingWindow = null;
let overlayWindow = null;

const shortcuts = {
  toggleFloating: "CommandOrControl+Space",
  emergencyStop: "CommandOrControl+Shift+Escape",
};
const devUrl = process.env.ORCHESTRA_UI_URL || "http://127.0.0.1:5173";

function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1240,
    height: 760,
    minWidth: 940,
    minHeight: 620,
    backgroundColor: "#18181a",
    title: "Orchestra",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  if (app.isPackaged) {
    mainWindow.loadFile(path.join(__dirname, "../dist/index.html"));
  } else {
    mainWindow.loadURL(devUrl);
  }
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function createFloatingWindow() {
  if (floatingWindow && !floatingWindow.isDestroyed()) {
    floatingWindow.show();
    floatingWindow.focus();
    return floatingWindow;
  }
  const { workArea } = screen.getPrimaryDisplay();
  floatingWindow = new BrowserWindow({
    width: 390,
    height: 220,
    minWidth: 320,
    minHeight: 150,
    maxWidth: 620,
    maxHeight: 680,
    x: workArea.x + workArea.width - 414,
    y: workArea.y + workArea.height - 244,
    frame: false,
    transparent: false,
    alwaysOnTop: true,
    resizable: true,
    skipTaskbar: false,
    backgroundColor: "#1e1e22",
    title: "Orchestra",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  const url = app.isPackaged
    ? `file://${path.join(__dirname, "../dist/index.html")}#floating`
    : `${devUrl}/#floating`;
  floatingWindow.loadURL(url);
  floatingWindow.on("closed", () => {
    floatingWindow = null;
  });
  return floatingWindow;
}

function createOverlayWindow() {
  if (overlayWindow && !overlayWindow.isDestroyed()) return overlayWindow;
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.bounds;
  overlayWindow = new BrowserWindow({
    x,
    y,
    width,
    height,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    hasShadow: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  // Click-through overlay: NEVER intercepts normal user mouse clicks
  overlayWindow.setIgnoreMouseEvents(true, { forward: true });
  overlayWindow.setAlwaysOnTop(true, "screen-saver");
  overlayWindow.loadFile(path.join(__dirname, "overlay.html"));
  overlayWindow.on("closed", () => {
    overlayWindow = null;
  });
  return overlayWindow;
}

function registerShortcuts() {
  globalShortcut.unregisterAll();
  const status = { toggleFloating: false, emergencyStop: false, conflicts: [] };
  try {
    status.toggleFloating = globalShortcut.register(shortcuts.toggleFloating, () => {
      if (floatingWindow && !floatingWindow.isDestroyed() && floatingWindow.isVisible()) {
        floatingWindow.hide();
      } else {
        createFloatingWindow();
      }
    });
    if (!status.toggleFloating) status.conflicts.push(`Shortcut in use: ${shortcuts.toggleFloating}`);
  } catch (e) {
    status.conflicts.push(String(e));
  }
  try {
    status.emergencyStop = globalShortcut.register(shortcuts.emergencyStop, () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send("orchestra:estop-hotkey");
      }
      if (floatingWindow && !floatingWindow.isDestroyed()) {
        floatingWindow.webContents.send("orchestra:estop-hotkey");
      }
      // Best-effort direct backend E-STOP trigger when shortcut fires
      fetch("http://127.0.0.1:8006/api/v1/desktop/emergency-stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Global E-STOP hotkey pressed", actor: "electron-hotkey" }),
      }).catch(() => {});
    });
    if (!status.emergencyStop) status.conflicts.push(`Shortcut in use: ${shortcuts.emergencyStop}`);
  } catch (e) {
    status.conflicts.push(String(e));
  }
  return status;
}

ipcMain.handle("orchestra:select-folder", async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ["openDirectory"],
    title: "Authorize Project Folder Scope for ORCHESTRA AI",
  });
  if (result.canceled || !result.filePaths.length) return null;
  return result.filePaths[0];
});

ipcMain.handle("orchestra:toggle-floating", (_evt, expand) => {
  const win = createFloatingWindow();
  if (typeof expand === "boolean") {
    win.setSize(expand ? 440 : 390, expand ? 520 : 210, true);
  }
  return { open: true };
});

ipcMain.handle("orchestra:hide-floating", () => {
  if (floatingWindow && !floatingWindow.isDestroyed()) floatingWindow.hide();
  return { open: false };
});

ipcMain.handle("orchestra:push-overlays", (_evt, items) => {
  const ov = createOverlayWindow();
  ov.webContents.send("orchestra:render-overlays", Array.isArray(items) ? items : []);
  return { pushed: Array.isArray(items) ? items.length : 0 };
});

ipcMain.handle("orchestra:update-shortcuts", (_evt, next) => {
  if (next?.toggleFloating) shortcuts.toggleFloating = String(next.toggleFloating);
  if (next?.emergencyStop) shortcuts.emergencyStop = String(next.emergencyStop);
  return { shortcuts, status: registerShortcuts() };
});

ipcMain.handle("orchestra:set-login-item", (_evt, openAtLogin) => {
  try {
    app.setLoginItemSettings({ openAtLogin: Boolean(openAtLogin) });
    return { ok: true, openAtLogin: Boolean(openAtLogin) };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
});

app.whenReady().then(() => {
  createMainWindow();
  createOverlayWindow();
  registerShortcuts();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createMainWindow();
  });
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
