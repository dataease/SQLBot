import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const root = fileURLToPath(new URL('.', import.meta.url))
const frontend = path.resolve(root, '../../../../frontend')
const require = createRequire(path.join(frontend, 'package.json'))
const { createServer } = await import(require.resolve('vite'))
const { default: vue } = await import(require.resolve('@vitejs/plugin-vue'))
const bridge = path.join(root, 'bridge.mjs')
const server = await createServer({
  configFile: false,
  root,
  cacheDir: '../../output/table-relationship-vite',
  plugins: [vue()],
  resolve: {
    alias: [
      { find: '@/api/datasource', replacement: bridge },
      {
        find: 'table-relationship',
        replacement: path.join(frontend, 'src/views/ds/TableRelationship.vue'),
      },
      { find: '@', replacement: path.join(frontend, 'src') },
      ...['vue', 'vue-i18n', 'element-plus-secondary', 'lodash-es', '@antv/x6'].map(name => ({
        find: name,
        replacement: path.join(frontend, 'node_modules', name),
      })),
    ],
  },
  server: {
    host: '127.0.0.1',
    port: 4291,
    strictPort: true,
    fs: { allow: [root, frontend] },
  },
})
await server.listen()
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    await server.close()
    process.exit()
  })
}
