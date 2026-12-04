import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev mode: React on :5173, every /api call is proxied to the FastAPI backend on :8000
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': 'http://localhost:8000' } },
})
