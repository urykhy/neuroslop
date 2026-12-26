import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

export default defineConfig(({ mode }) => ({
  plugins: [svelte()],
  ...(mode === 'connection' && {
    base: './',
    build: { outDir: 'dist-connection', rollupOptions: { input: 'connection.html' } },
  }),
}));
