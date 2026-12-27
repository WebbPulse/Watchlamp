import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const app = await import(
  pathToFileURL(join(process.cwd(), 'eslint.config.js')).href
);

export default app.default;
