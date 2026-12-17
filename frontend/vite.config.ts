import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"
import { fileURLToPath, URL } from "node:url"
import { defineConfig } from "vitest/config"

const proxyTarget = process.env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000"

// The console talks to the API through the same two paths whether it is served by the dev
// server or by `vite preview`; preview does not inherit server.proxy, so it is named once here
// and given to both. The browser tests run against the preview build.
const proxy = {
  "/api": {
    target: proxyTarget,
    changeOrigin: false,
    ws: true,
  },
  "/frames": {
    target: proxyTarget,
    changeOrigin: false,
  },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    chunkSizeWarningLimit: 1000,
  },
  server: {
    host: "0.0.0.0",
    port: 5173,
    allowedHosts: true,
    proxy,
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    proxy,
  },
  test: {
    // Every unit test in the console, wherever it lives. `vitest run src` used to skip a test
    // dropped under frontend/tests/ without saying so. The Playwright specs live in
    // tests/e2e and are run by Playwright, against the build, not here.
    include: ["src/**/*.{test,spec}.{ts,tsx}", "tests/unit/**/*.{test,spec}.{ts,tsx}"],
    exclude: ["**/node_modules/**", "**/dist/**", "tests/e2e/**"],
  },
})
