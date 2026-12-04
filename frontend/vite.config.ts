import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base "./" is required: the demo is served from the GitHub Pages
// subpath /voice-ops-workbench/, where absolute /assets paths break.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: { outDir: "../docs", emptyOutDir: true },
});
