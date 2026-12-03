import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  define: {
    "process.env.NODE_ENV": JSON.stringify("production")
  },
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: false,
    sourcemap: true,
    minify: "esbuild",
    lib: {
      entry: resolve(__dirname, "src/register.ts"),
      name: "TenderAIReadinessWidget",
      formats: ["es", "iife"],
      fileName: (format) =>
        format === "iife"
          ? "element/tender-ai-widget.iife.js"
          : "element/tender-ai-widget.js"
    }
  }
});
