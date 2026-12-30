import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 개발할 때는 /games 요청을 FastAPI(8000번)로 넘긴다
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/games': 'http://127.0.0.1:8000' } },
});
