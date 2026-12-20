import { useEffect, useState } from 'react'

export type Palette = { id: string; name: string; colors: string[] }
export type MaterialLibraryProps = { activePanel?: { id: string; script?: string }; onApply?: (palette: Palette) => Promise<void> }
const DEFAULT_PALETTES: Palette[] = [
  { id: 'nature', name: 'Nature', colors: ['#1B9E77', '#D95F02', '#7570B3', '#E7298A', '#66A61E'] },
  { id: 'academic', name: 'Academic', colors: ['#3B5BA9', '#E07A5F', '#81B29A', '#F2CC8F', '#264653'] },
  { id: 'okabe-ito', name: 'Okabe–Ito', colors: ['#0072B2', '#E69F00', '#009E73', '#CC79A7', '#56B4E9'] },
]
const KEY = 'tavotto.material-library.palettes'
export function MaterialLibrary({ activePanel, onApply }: MaterialLibraryProps) {
  const [palettes, setPalettes] = useState<Palette[]>(DEFAULT_PALETTES)
  const [copied, setCopied] = useState<string | null>(null)
  useEffect(() => { try { const raw = localStorage.getItem(KEY); if (raw) setPalettes(JSON.parse(raw)) } catch { /* keep defaults */ } }, [])
  const save = (next: Palette[]) => { setPalettes(next); localStorage.setItem(KEY, JSON.stringify(next)) }
  const importPalette = () => {
    const raw = window.prompt('粘贴 JSON 配色（如 {"name":"我的配色","colors":["#123456"]}）')
    if (!raw) return
    try { const value = JSON.parse(raw); if (!value.name || !Array.isArray(value.colors)) throw new Error(); save([...palettes, { id: crypto.randomUUID(), name: value.name, colors: value.colors }]) } catch { window.alert('配色 JSON 格式不正确') }
  }
  return <section className="mb-3 rounded-md bg-surface-2 p-2" aria-label="素材库">
    <div className="mb-2 flex items-center justify-between"><strong className="text-xs">素材库 · 科研配色</strong><button className="text-xs text-accent" onClick={importPalette}>导入</button></div>
    <div className="flex flex-col gap-2">{palettes.map((p) => <div key={p.id} className="rounded border border-border bg-surface p-2">
      <div className="mb-1 text-xs text-ink-2">{p.name}</div><div className="flex gap-1">{p.colors.map((color) => <button key={color} title={`${color}（点击复制）`} aria-label={`复制 ${color}`} className="h-5 min-w-5 rounded" style={{ backgroundColor: color }} onClick={() => { void navigator.clipboard?.writeText(color); setCopied(color); setTimeout(() => setCopied(null), 900) }} />)}</div>
      <div className="mt-1 flex flex-wrap gap-1 text-[10px] text-ink-3">{p.colors.map((color) => <button key={`${p.id}-${color}`} onClick={() => { void navigator.clipboard?.writeText(color); setCopied(color) }} className="font-mono hover:text-ink">{copied === color ? '已复制' : color}</button>)}</div>
    </div>)}</div>
  </section>
}
