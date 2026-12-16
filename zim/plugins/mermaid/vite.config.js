import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

export default defineConfig({
  root: fileURLToPath(new URL("./frontend/", import.meta.url)),
  base: "./",
  build: {
    outDir: fileURLToPath(new URL("./mermaid_zim/web/", import.meta.url)),
    emptyOutDir: true,
    modulePreload: { polyfill: false },
  },
});
