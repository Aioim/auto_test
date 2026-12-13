import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    // Pin to IPv4 loopback. With `host: 'localhost'` Vite 8 binds only to the
    // first address Node resolves, which is `::1` on Windows here, while the
    // Tauri WebView2 loads `127.0.0.1` — the navigation then fails and the
    // window stays blank. See docs/workspace-data-layer.md for the dev flow.
    host: '127.0.0.1',
    port: 1420,
    strictPort: true,
  },
  build: {
    rollupOptions: {
      output: {
        // Keep the React/runtime vendor code in a long-lived chunk instead of
        // re-downloading it whenever application code changes.
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return
          if (id.includes('react') || id.includes('scheduler')) {
            return 'vendor-react'
          }
          return 'vendor'
        },
      },
    },
  },
})
