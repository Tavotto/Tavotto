/**
 * 舞台靠选择器认真组件（压淡、隐藏、指示圈、镜头取景、像用户那样点真按钮）：这些锚点要么是产品组件上的 `data-*` 属性，
 * 要么是界面原文。有人在产品里改了名 / 改了文案，舞台会**悄悄**失效（压淡落空、指示圈找不到目标、演示点不到按钮）——
 * 这里把舞台用到的每一个锚点对着产品源码与中文文案核一遍，改名就红。
 *
 * 判据的主语：舞台源码（`stage.css`、`StageApp.tsx`、`example.ts`）里出现的锚点 ×「产品源码（不含测试、不含舞台自己）」
 * 与「中文界面文案」。舞台自己挂的属性（`data-stage-*` 等）不在核对范围里。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = resolve(HERE, '..')

/** 舞台自己挂上的属性：不在产品组件里，不核 */
const STAGE_OWN = new Set(['data-stage-file', 'data-stage-indicator', 'data-stage-focus', 'data-stage-pressing', 'data-stage-interactive', 'data-stage-moment', 'data-stage-root', 'data-stage-demo', 'data-held', 'data-moving', 'data-pressing', 'data-ring-follow', 'data-theme'])

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (/\.(ts|tsx)$/.test(name) && !/\.test\.(ts|tsx)$/.test(name)) out.push(p)
  }
  return out
}

const productSource = walk(SRC)
  .filter((p) => !relative(SRC, p).startsWith('onboardingStage'))
  .map((p) => readFileSync(p, 'utf8'))
  .join('\n')

const stageSource = ['stage.css', 'StageApp.tsx', 'example.ts'].map((f) => readFileSync(join(HERE, f), 'utf8')).join('\n')

const zh = (ns: string) => readFileSync(join(SRC, 'i18n/locales/zh-CN', `${ns}.json`), 'utf8')
const zhText = readdirSync(join(SRC, 'i18n/locales/zh-CN'))
  .filter((f) => f.endsWith('.json'))
  .map((f) => zh(f.replace(/\.json$/, '')))
  .join('\n')

const attrs = [...new Set([...stageSource.matchAll(/\[(data-[a-z0-9-]+)/g)].map((m) => m[1]!))].filter((a) => !STAGE_OWN.has(a))

describe('舞台用到的 data-* 锚点在产品组件里仍然存在', () => {
  it('扫描没瞎：认出了一批锚点', () => {
    expect(attrs.length).toBeGreaterThan(20)
    expect(attrs).toContain('data-inspector-panel')
  })
  it.each(attrs)('%s', (attr) => {
    // JSX 里写作 `data-xxx` 或 `data-xxx=`；组件里经 props 拼出来的写法同样以这个名字出现
    expect(productSource.includes(attr), `${attr} 在产品源码里找不到——改名了？舞台的选择器要跟着改`).toBe(true)
  })
})

/** 舞台按界面原文认的按钮 / 文字（真组件里没有稳定锚点的那几处）：中文文案里必须仍有这句 */
const UI_TEXTS = ['打开并运行', '开始导出', '版面预览', '撤销', '收起', '先不改', '已按建议改了', '改这', '右下', '下中']

describe('舞台按原文认的界面文字在中文文案里仍然存在', () => {
  it.each(UI_TEXTS)('%s', (text) => {
    expect(stageSource.includes(text), `舞台里已不再用「${text}」，从这张表里删掉`).toBe(true)
    expect(zhText.includes(text), `中文文案里没有「${text}」——改了文案？舞台按原文找按钮会落空`).toBe(true)
  })
})
