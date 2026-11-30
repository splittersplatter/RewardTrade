import { defineConfig } from 'vite';
export default defineConfig({ server: { proxy: { '/api': { target: process.env.API_ORIGIN || 'http://localhost:5000', rewrite: p => p.replace(/^\/api/, '') } } } });
