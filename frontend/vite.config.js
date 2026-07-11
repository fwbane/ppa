import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        // New FastAPI backend (backend/app), typically run via
        // `uvicorn app.main:app --port 8000` from the backend/ directory.
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'jsdom',
    // Required so @testing-library/jest-dom's side-effect import (which
    // calls the global expect.extend(...) at module-load time) has a global
    // `expect` to attach to.
    globals: true,
  },
})
