import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components-secondary/vite'
import { ElementPlusResolver } from 'unplugin-vue-components-secondary/resolvers'
import path from 'path'
import svgLoader from 'vite-svg-loader'
import legacy from '@vitejs/plugin-legacy'
import { tinymceAssets } from './vite/tinymce'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd())
  // Opt out with SQLBOT_LEGACY=false (npm run build:modern) to skip the
  // duplicate Babel/legacy bundle, which dominates build time and memory.
  const withLegacy = process.env.SQLBOT_LEGACY !== 'false'
  console.info(mode)
  console.info(env)
  return {
    base: './',
    plugins: [
      vue(),
      tinymceAssets(),
      AutoImport({
        resolvers: [ElementPlusResolver()],
        eslintrc: {
          enabled: false,
        },
      }),
      Components({
        resolvers: [ElementPlusResolver()],
      }),
      svgLoader({
        svgo: false,
        defaultImport: 'component', // or 'raw'
      }),
      ...(withLegacy
        ? [
            legacy({
              targets: ['Chrome >= 81'],
              polyfills: true,
              modernPolyfills: true,
            }),
          ]
        : []),
    ],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    css: {
      preprocessorOptions: {
        less: {
          javascriptEnabled: true,
        },
      },
    },
    build: {
      target: 'chrome81',
      chunkSizeWarningLimit: 2000,
      rollupOptions: {
        output: {
          manualChunks: {
            'element-plus-secondary': ['element-plus-secondary'],
          },
        },
      },
    },
    optimizeDeps: {
      esbuildOptions: {
        target: 'chrome81',
      },
    },
    esbuild: {
      jsxFactory: 'h',
      jsxFragment: 'Fragment',
    },
  }
})
