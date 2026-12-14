import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev/preview proxy to the FastAPI backend so the UI can use relative URLs (same as nginx in Docker).
const target = process.env.SMARTCT_API_URL ?? 'http://localhost:8000'
const proxy = {
  '/api': { target, changeOrigin: true },
  '/fhir': { target, changeOrigin: true },
  '/health': { target, changeOrigin: true },
  '/docs': { target, changeOrigin: true },
  '/openapi.json': { target, changeOrigin: true },
  '/ws': { target, ws: true, changeOrigin: true },
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy },
  preview: { proxy },
  build: {
    rolldownOptions: {
      output: {
        // React gets its own chunk (loaded up front); the chart library, used only by the Digital Twin, gets a
        // separate cacheable chunk that loads with that tab. Priority keeps React out of the charts group, which
        // would otherwise pull it in as a dependency of recharts.
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 20 },
            { name: 'charts', test: /node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|redux|@reduxjs|react-redux|use-sync-external-store)[\\/]/, priority: 10 },
          ],
        },
      },
    },
  },
})
