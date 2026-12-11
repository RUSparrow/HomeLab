// Мост между интерфейсом (тот же, что у сайта :8091) и системой: принтеры, печать, Word → PDF.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktop", {
  printers: () => ipcRenderer.invoke("printers"),
  print: (opts) => ipcRenderer.invoke("print", opts),
  convert: (name, bytes) => ipcRenderer.invoke("convert", name, bytes),
  onOpenFile: (cb) => ipcRenderer.on("open-file", (_e, name, bytes) => cb(name, bytes)),
});
