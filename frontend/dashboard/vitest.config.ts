import react from '@vitejs/plugin-react';
import { defineAppTestConfig } from '@webbpulse/vitest-config';

export default defineAppTestConfig({
  plugins: [react()],
  setupFiles: ['./src/test-setup.ts'],
  test: { css: { include: [/(theme|fonts)\.css/] } },
});
