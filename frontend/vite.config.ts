import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

export default defineConfig(({ mode }) => {
  // API 目标：优先 VITE_API_URL，默认本机后端 127.0.0.1:18080（纯前后端，无容器网络）
  const env = loadEnv(mode, process.cwd(), '')
  const apiTarget = env.VITE_API_URL || 'http://127.0.0.1:18080'

  return {
    plugins: [react()],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      // 纯本地开发，默认只监听回环地址；需要局域网访问时设 VITE_DEV_HOST=0.0.0.0
      host: env.VITE_DEV_HOST || '127.0.0.1',
      port: 15173,
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
  }
})
