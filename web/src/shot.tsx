import { createRoot } from 'react-dom/client'
import { initI18n } from './i18n'
import { applyTheme } from './lib/theme'
import { TooltipProvider } from './components/ui/Tooltip'
import { ConnectAiDialog } from './components/settings/connectAi/ConnectAiDialog'
import { useAiStore } from './store/aiStore'
import { ChangePlanCard } from './components/changePlan/ChangePlanCard'
import { useChangePlanStore, type PlanEntry } from './store/changePlanStore'
import { connectCapsOf, vendor } from './components/settings/testCaps'
import './index.css'

initI18n()
const q = new URLSearchParams(location.search)
const theme = q.get('theme') === 'dark' ? 'dark' : 'light'
document.documentElement.setAttribute('data-theme', theme)
void applyTheme
const what = q.get('what') ?? 'dialog'
const json = (b: unknown) => new Response(JSON.stringify(b), { headers: { 'Content-Type': 'application/json' } })
globalThis.fetch = (async () => json({})) as typeof fetch

const V = [
  vendor('openai', { label: 'OpenAI', region: 'global', connect: 'login', methods: [{ id: 'sub', kind: 'login', label_key: 'method.subscription', agent: 'codex', connection_id: 'sub:codex', available: true }, { id: 'api', kind: 'key', label_key: 'method.apiKey', catalog_id: 'openai', available: true }] }),
  vendor('anthropic', { label: 'Claude', region: 'global', connect: 'login', methods: [{ id: 'api', kind: 'key', label_key: 'method.apiKey', catalog_id: 'anthropic', available: true }] }),
  vendor('deepseek', { label: 'DeepSeek' }),
  vendor('moonshot', { label: 'Kimi' }),
  vendor('dashscope', { label: '通义千问' }),
]
useAiStore.setState({ caps: { ...connectCapsOf(), vendors: V } as never })

const entry = {
  key: 'k1', from: 'assistant', kind: 'vector', pj: null, panelId: '', fileId: '', source: { file: '', script: '', rev: '' } as never,
  documentId: 'd', loadSeq: 0, canvasId: 'c', createdAt: 0, status: 'ready', planId: 'p1', plan: { id: 'p1', version: 1, groups: [], unhandled: [], preview: { before: '', after: '' } }, unchecked: {}, instruction: '把受体画成跨膜、配体画在外面',
  vector: {
    result: { ok: true, errors: [], objects: [], echo: ['新增示意图框', '新增受体（3 个部件）', '新增配体与箭头'], changes: [], screenshots_sent: true, unmeasured: {} },
    holds: () => true, landed: () => false, groups: [],
  },
} as unknown as PlanEntry
useChangePlanStore.setState({ entries: { k1: entry }, order: ['k1'] } as never)

const App = () =>
  what === 'dialog' ? (
    <ConnectAiDialog open list="all" onClose={() => {}} />
  ) : (
    <div style={{ width: 360, margin: 24 }}>
      <ChangePlanCard entry={entry} />
    </div>
  )
createRoot(document.getElementById('root')!).render(<TooltipProvider><App /></TooltipProvider>)
