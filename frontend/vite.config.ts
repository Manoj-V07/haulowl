import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const backendTarget = process.env.VITE_BACKEND_URL || 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          maplibre: ['maplibre-gl'],
          charts: ['recharts'],
          flow: ['@xyflow/react'],
        },
      },
    },
  },
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': {
        target: backendTarget,
        changeOrigin: true,
        ws: true,
      },
      '/profiles': { target: backendTarget, changeOrigin: true },
      '/telemetry': { target: backendTarget, changeOrigin: true },
      '/driver': { target: backendTarget, changeOrigin: true, ws: true },
      '/incidents': { target: backendTarget, changeOrigin: true, ws: true },
      '/dispatcher': { target: backendTarget, changeOrigin: true },
      '/navigation': { target: backendTarget, changeOrigin: true },
    },
  },
});
