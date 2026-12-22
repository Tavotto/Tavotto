// Only the isolated qualification build includes the workload and queue counters.
// Keep the actual application's entry, React, compiler settings and API client.
import { access, mkdir } from 'node:fs/promises'
import path from 'node:path'
import { build } from 'vite'

const outDir = process.argv[2]
if (!outDir || !path.isAbsolute(outDir)) throw Error('expected a new absolute output directory')
process.chdir(path.dirname(import.meta.dirname))
await mkdir(outDir)
const extra = new Map([
  [path.resolve('src/appMain.tsx'), "import '/scripts/browser-soak.mjs'"],
  [path.resolve('src/store/previewQueue.ts'), 'export function previewDepth() { return sending.size + timers.size }'],
  [path.resolve('src/store/renderStore.ts'), 'export function renderDepth() { return inflight.size + lastRenderProgress.size }'],
])
await build({
  build: { outDir, emptyOutDir: false },
  plugins: [{
    name: 'mixed-browser-qualification',
    enforce: 'pre',
    transform(source, id) {
      if (extra.has(id)) {
        const addition = extra.get(id)
        extra.delete(id)
        return source + '\n' + addition + '\n'
      }
    },
  }],
})
if (extra.size) throw Error('missing workload inputs')
await access(path.join(outDir, 'index.html'))
