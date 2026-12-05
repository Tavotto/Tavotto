// 新手引导舞台（ADR 0229）的体积预算：超了就让构建失败。
// 夹具源文件：每份 story ≤ 600 KB、JSON 合计 ≤ 2.5 MB、回放表 ≤ 20 KB、PNG 合计 ≤ 1.3 MB；
// 开发预览页不进产物；构建产物：舞台入口 chunk（entry-*.js，先于隔离层同步加载的那一份）≤ 20 KB；主入口的静态导入里不得出现舞台的 chunk。
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..')
const FIX = join(WEB, 'src/onboardingStage/fixtures')
const DIST = resolve(WEB, process.argv[2] ?? 'dist')
const KB = 1024
const errors = []
const size = (p) => statSync(p).size
const files = readdirSync(FIX)

let json = 0
let png = 0
for (const f of files) {
  const n = size(join(FIX, f))
  if (f.endsWith('.json')) json += n
  if (f.endsWith('.png')) png += n
  if (/^story-.+\.json$/.test(f) && n > 600 * KB) errors.push(`${f} ${Math.round(n / KB)} KB > 600 KB`)
}
if (json > 2.5 * KB * KB) errors.push(`夹具 JSON 合计 ${(json / KB / KB).toFixed(2)} MB > 2.5 MB`)
if (png > 1.3 * KB * KB) errors.push(`夹具 PNG 合计 ${(png / KB / KB).toFixed(2)} MB > 1.3 MB`)
if (size(join(FIX, 'responses.json')) > 20 * KB) errors.push('responses.json > 20 KB')

const assets = join(DIST, 'assets')
const entry = readdirSync(assets).filter((f) => /^entry-[\w-]+\.js$/.test(f))
if (entry.length !== 1) errors.push(`舞台入口 chunk 应有 1 个，实有 ${entry.length}`)
for (const f of entry) if (size(join(assets, f)) > 20 * KB) errors.push(`${f} ${Math.round(size(join(assets, f)) / KB)} KB > 20 KB`)
const html = readFileSync(join(DIST, 'index.html'), 'utf8')
const main = /src="\/assets\/([^"]+\.js)"/.exec(html)?.[1]
if (!main) errors.push('index.html 里找不到主入口')
else {
  const src = readFileSync(join(assets, main), 'utf8')
  // 主入口只许经动态 import 引到舞台；静态 import 语句里出现舞台 chunk 就是分流失效
  const statics = [...src.matchAll(/^import[^;]*?from\s*["']\.\/([^"']+)["']/gm)].map((m) => m[1])
  const leaked = statics.filter((f) => /^(entry|boot|story-|StageApp)/.test(f))
  if (leaked.length) errors.push(`主入口静态导入了舞台 chunk：${leaked.join(', ')}`)
}

// 新手引导的开发预览（`story-preview.html` → `src/dev/storyPreview.tsx`）只在 vite 开发服务器上：产物里不得有它
if (readdirSync(DIST).some((f) => /^story-preview/.test(f))) errors.push('产物里有开发预览页 story-preview.html')
if (readdirSync(assets).some((f) => f.endsWith('.js') && readFileSync(join(assets, f), 'utf8').includes('story preview is dev-only')))
  errors.push('产物里有开发预览模块 storyPreview')

if (errors.length) {
  console.error('onboarding-stage-budget: 超预算\n  ' + errors.join('\n  '))
  process.exit(1)
}
console.log(`onboarding-stage-budget: 夹具 JSON ${(json / KB / KB).toFixed(2)} MB、PNG ${(png / KB / KB).toFixed(2)} MB；舞台入口 ${entry.map((f) => Math.round(size(join(assets, f)) / KB) + ' KB').join('')}`)
