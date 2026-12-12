import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The ops server (port 8100) serves web/dist at `/` in production, so the app
// uses relative URLs. In dev, these paths are proxied to it.
const OPS = 'http://localhost:8100'
const paths = ['/events', '/graph', '/incident', '/reset', '/chaos', '/approve', '/state', '/health']
const proxy = Object.fromEntries(paths.map((p) => [p, { target: OPS, changeOrigin: true }]))

export default defineConfig({
  plugins: [react()],
  base: './',
  server: { proxy },
  preview: { proxy },
})
