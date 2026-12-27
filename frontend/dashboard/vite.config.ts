import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  publicDir: '../brand/public',
  resolve: { dedupe: ['react', 'react-dom'] },
  server: { port: 5173, host: true, fs: { allow: ['.', '../brand'] } },
});
