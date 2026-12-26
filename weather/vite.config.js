import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { sources } from './src/workCalendar.js';

const proxy = Object.fromEntries(Object.entries(sources).map(([region, source]) => [
  `^/calendar/${region}$`, {
    target: new URL(source).origin, changeOrigin: true,
    rewrite: () => new URL(source).pathname,
    configure(server) {
      server.on('proxyReq', request => {
        request.removeHeader('cookie');
        request.removeHeader('authorization');
      });
      server.on('proxyRes', response => {
        response.headers['content-type'] = 'text/plain; charset=utf-8';
        delete response.headers['set-cookie'];
      });
    },
  },
]));
export default defineConfig({ plugins: [svelte()], server: { proxy } });
