import { defineConfig } from 'vite';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('.', import.meta.url));
export default defineConfig({
  base: './',
  build: {
    rollupOptions: {
      input: {
        landing: resolve(root, 'index.html'),
        workbench: resolve(root, 'workbench.html'),
        handoff: resolve(root, 'handoff.html'),
      },
    },
  },
});
