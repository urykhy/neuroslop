import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

export default defineConfig({ base: './', plugins: [svelte()], build: {
  chunkSizeWarningLimit: 700,
  rolldownOptions: { input: ['index.html', 'session.html'].map(file => fileURLToPath(new URL(file, import.meta.url))) }
} });
