import { defineConfig } from 'vite';

const apiTarget = process.env.VITE_DEV_API || 'http://127.0.0.1:8001';

export default defineConfig({
  base: process.env.VITE_BASE || '/',
  server: {
    port: 5174,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
});
