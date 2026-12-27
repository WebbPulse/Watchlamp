import { createRequire } from 'node:module';

const requireFromTool = createRequire(process.argv[1] ?? import.meta.url);

export default requireFromTool('@webbpulse/eslint-config/prettier');
