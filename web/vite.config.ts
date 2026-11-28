import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath } from 'node:url'

const path = (p: string) => fileURLToPath(new URL(p, import.meta.url))

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path('./src') } },
  build: {
    chunkSizeWarningLimit: 4000,
    rolldownOptions: { input: { index: path('./index.html'), validate: path('./validate.html'), print: path('./print.html'), video: path('./video.html') } },
  },
})
