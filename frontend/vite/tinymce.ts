import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { send, type Plugin } from 'vite'

// SQText bundles the core, theme and plugins. Serve its model, styles and notices from the same package.
const files = {
  'models/dom/model.min.js': 'text/javascript',
  'skins/ui/oxide/skin.min.css': 'text/css',
  'skins/ui/oxide/content.inline.min.css': 'text/css',
  'license.txt': 'text/plain',
  'notices.txt': 'text/plain',
}

export function tinymceAssets(): Plugin {
  const { resolve } = createRequire(import.meta.url)
  const assets = new Map(
    Object.entries(files).map(([file, type]) => {
      const fileName = `tinymce/${file}`
      const source = readFileSync(resolve(fileName))
      return [`/${fileName}`, { fileName, source, type }]
    })
  )

  return {
    name: 'sqlbot:tinymce-assets',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const asset = assets.get(req.url?.split('?')[0] ?? '')
        if (!asset || (req.method !== 'GET' && req.method !== 'HEAD')) return next()
        send(req, res, asset.source, asset.type, {})
      })
    },
    generateBundle() {
      for (const { fileName, source } of assets.values()) {
        this.emitFile({ type: 'asset', fileName, source })
      }
    },
  }
}
