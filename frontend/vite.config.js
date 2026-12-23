import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    // Pin the host so the SPA and VITE_API_URL share one site; ``localhost``
    // and ``127.0.0.1`` are distinct hosts for cookies and trigger SameSite
    // blocking plus duplicate cookie jars.
    host: '127.0.0.1',
    port: 5173,
    open: true,
  },
});
