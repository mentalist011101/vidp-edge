/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Une seule origine (F5) : en développement, le serveur de Vite relaie /api et /media vers le
// Cloud (Compose de dev : port 8001), comme Nginx en déploiement. Aucune requête CORS.
const cloud = process.env.VIDP_CLOUD_URL ?? 'http://localhost:8001'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { '/api': cloud, '/media': cloud },
  },
  preview: {
    proxy: { '/api': cloud, '/media': cloud },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
  },
})
