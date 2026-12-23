import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.WEB_PORT) || 5173,
    host: true,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || `http://127.0.0.1:${process.env.PORT || 8100}`,
        changeOrigin: true,
        secure: false,
      },
      '/public': {
        target: process.env.VITE_API_TARGET || `http://127.0.0.1:${process.env.PORT || 8100}`,
        changeOrigin: true,
        secure: false,
      }
    }
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
          redux: ['@reduxjs/toolkit', 'react-redux'],
          motion: ['framer-motion'],
          icons: ['lucide-react'],
        }
      }
    }
  }
});
