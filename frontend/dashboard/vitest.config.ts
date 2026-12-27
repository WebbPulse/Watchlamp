import react from '@vitejs/plugin-react';
import { defineAppTestConfig } from '@webbpulse/vitest-config';
import { mergeConfig } from 'vitest/config';

export default mergeConfig(
  defineAppTestConfig({
    plugins: [react()],
    setupFiles: ['./src/test-setup.ts'],
    test: { css: { include: [/(theme|fonts)\.css/] } },
  }),
  { resolve: { dedupe: ['react', 'react-dom'] } }
);
