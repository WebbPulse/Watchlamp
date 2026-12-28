import react from '@vitejs/plugin-react';
import { defineAppTestConfig } from '@webbpulse/vitest-config';
import { mergeConfig } from 'vitest/config';

export default mergeConfig(
  defineAppTestConfig({
    plugins: [react()],
    test: { css: { include: [/(theme|fonts|status)\.css/] } },
  }),
  { resolve: { dedupe: ['react', 'react-dom'] } }
);
