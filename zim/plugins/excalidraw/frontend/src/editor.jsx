import React from "react";
import { createRoot } from "react-dom/client";
import { Excalidraw, exportToCanvas, serializeAsJSON } from "@excalidraw/excalidraw";
import "@excalidraw/excalidraw/index.css";
import "./editor.css";

window.EXCALIDRAW_ASSET_PATH = new URL("./excalidraw-assets/", document.baseURI).href;

const send = (kind, fields = {}) =>
  window.webkit.messageHandlers.editor.postMessage(JSON.stringify({ kind, ...fields }));

let api;
let baseline;
let pendingSave;
const root = createRoot(document.getElementById("root"));
const snapshot = () => serializeAsJSON(
  api.getSceneElements(), api.getAppState(), api.getFiles(), "local",
);

async function commitText() {
  document.activeElement?.blur();
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}

window.zimEditor = {
  load(scene) {
    root.render(
      <Excalidraw
        initialData={{ ...scene, scrollToContent: true }}
        excalidrawAPI={(instance) => { api = instance; }}
        onChange={(_elements, state) => {
          if (baseline === undefined && api && !state.isLoading) {
            baseline = snapshot();
            send("ready");
          }
        }}
        UIOptions={{ canvasActions: {
          loadScene: false, saveToActiveFile: false, saveAsImage: false, export: false,
        } }}
        validateEmbeddable={false}
        onLinkOpen={(_element, event) => event.preventDefault()}
        handleKeyboardGlobally
      />,
    );
  },

  async checkClose() {
    try {
      await commitText();
      send("close-state", { dirty: snapshot() !== baseline });
    } catch (error) {
      send("error", { message: String(error) });
    }
  },

  async save() {
    try {
      await commitText();
      const scene = snapshot();
      const elements = api.getSceneElements();
      const appState = api.getAppState();
      let canvas;
      if (elements.length) {
        canvas = await exportToCanvas({
          elements, appState: { ...appState, exportBackground: true, exportWithDarkMode: false },
          files: api.getFiles(), maxWidthOrHeight: 1000, exportPadding: 16,
        });
      } else {
        canvas = document.createElement("canvas");
        canvas.width = 160;
        canvas.height = 90;
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = appState.viewBackgroundColor || "#fff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }
      pendingSave = scene;
      send("save", { scene, png: canvas.toDataURL("image/png") });
    } catch (error) {
      send("error", { message: String(error) });
    }
  },

  saved() {
    baseline = pendingSave;
    pendingSave = undefined;
    send("saved");
  },
};

window.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    event.stopPropagation();
    send("request-save");
  }
}, true);

send("loaded");
