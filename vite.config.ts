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
})
