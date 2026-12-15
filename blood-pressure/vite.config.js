import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

export default defineConfig({ base: './', plugins: [svelte()], cacheDir: '.dev/pressure-vite', build: { outDir: '.dev/pressure-web' } });
