import { cpSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const require = createRequire(import.meta.url);
const outDir = fileURLToPath(new URL("./excalidraw_zim/web/", import.meta.url));

export default defineConfig({
  root: fileURLToPath(new URL("./frontend/", import.meta.url)),
  base: "./",
  build: {
    outDir,
    emptyOutDir: true,
    modulePreload: { polyfill: false },
  },
  plugins: [{
    name: "bundle-excalidraw-fonts",
    closeBundle() {
      const distribution = dirname(require.resolve("@excalidraw/excalidraw"));
      cpSync(join(distribution, "fonts"), join(outDir, "excalidraw-assets", "fonts"), { recursive: true });
    },
  }],
});
