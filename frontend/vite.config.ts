import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const api = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Same paths as the production proxy, so the app never needs an API address.
  server: { proxy: { '/api': api, '/health': api } },
  // Files that are inlined as data: addresses would be blocked by our security policy.
  build: { assetsInlineLimit: 0 },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: './src/test-setup.ts',
    restoreMocks: true,
  },
})
