import { createRequire } from 'node:module';
import { join } from 'node:path';

const requireFromApp = createRequire(join(process.cwd(), 'package.json'));

export default requireFromApp('@webbpulse/eslint-config/prettier');
