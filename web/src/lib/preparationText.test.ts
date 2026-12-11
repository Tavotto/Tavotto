import { describe, expect, it } from 'vitest'
import { prepRowKey, prepView, withAiUnavailable, type PrepContext } from '@/lib/preparationText'
import type { Remedy } from '@/lib/fixRemedy'
import golden from '../../../tests/golden/fix_remedy_vectors.json'
import { capturedOf, finishedWithFigures, type PrepEntry } from '@/store/projectPreparationStore'
import type { PreparationReport } from '@/lib/api'
import { t } from '@/i18n'

const lost: PrepEntry = {
  key: 'k',
  target: { script: 'a.py' } as PrepEntry['target'],
  pj: null,
  report: null,
  connection: 'lost',
  restarted: false,
  rejection: null,
  failure: null,
  pending: null,
  editing: [],
  editRenders: {},
  armed: false,
  armMaybe: false,
  armMaybeBaseline: null,
  armMaybeFrom: null,
  wantsRun: false,
  allowRerun: true,
  transferFrom: null,
  placeIn: null,
}
const ctx: PrepContext = { argsChanged: false, editReady: false, missingArgs: null }

describe('断线那一句（ADR 0129）', () => {
  it('其它原因的断线：照旧说「正在重连」', () => {
    const v = prepView(lost, ctx)
    expect(v.state).toBe('offline')
    expect(v.sentence.key).toBe('offline')
    expect(t('prep.line.offline', { ns: 'workspace' })).toContain('…')
  })

  it('壳已确认引擎退出：不再说「正在重连」（没人在重连），改说引擎已停止', () => {
    const v = prepView(lost, { ...ctx, engineExited: true })
    expect(v.state).toBe('offline')
    expect(v.sentence.key).toBe('engineStopped')
    expect(t('prep.line.engineStopped', { ns: 'workspace' })).not.toMatch(/重连|reconnect/i)
  })

  it('连接没断时 engineExited 不影响别的卡片', () => {
    const ok = { ...lost, connection: 'ok' as const }
    expect(prepView(ok, { ...ctx, engineExited: true }).sentence.key).toBe('checking')
  })
})

describe('部分捕获（#1134）：partial + succeeded 不是 completed', () => {
  const partial = {
    phase: 'partial',
    outcome: { kind: 'succeeded' },
    target: { kind: 'script', script: 'a.py' },
    captured: [{ stem: 'good' }],
    failed_figures: [{ stem: 'bad', code: 'preview_capture_failed' }],
    actions: [],
  } as unknown as PreparationReport
  const entry = { ...lost, connection: 'ok', report: partial } as PrepEntry

  it('标题点名失败的图并给 N/M，主按钮仍是进入编辑', () => {
    const v = prepView(entry, ctx)
    expect(v.state).toBe('completed_partial')
    expect(v.sentence.key).toBe('completedPartial')
    expect(v.sentence.values).toMatchObject({ done: 1, total: 2, names: 'bad' })
    expect(v.primary?.kind).toBe('enter_edit')
    expect(v.tone).toBe('bad')
  })

  it('全部成功仍是 completed；没出图的 partial 不算有图', () => {
    const ok = { ...partial, phase: 'completed', failed_figures: [] } as PreparationReport
    expect(prepView({ ...entry, report: ok }, ctx).state).toBe('completed')
    const noFigure = { ...partial, outcome: { kind: 'execution_finished_no_figure' } } as PreparationReport
    expect(finishedWithFigures(noFigure)).toBe(false)
    expect(capturedOf(noFigure)).toEqual([])
    expect(capturedOf(partial)).toHaveLength(1)
  })

  it('脚本库的行也如实说 N/M', () => {
    expect(prepRowKey(entry)).toEqual({ key: 'capturedPartial', values: { done: 1, total: 2 } })
  })
})

describe('智能修复（ADR 0148）：主按钮读 remedy，每张失败卡都有「交给 AI 修复」', () => {
  const action = (kind: string) => ({ id: `a-${kind}`, kind, config_revision: 1, impact: {} })
  const failed = (remedy?: unknown, over: Record<string, unknown> = {}) =>
    ({
      phase: 'action_required',
      // 通用失败码（不是 script_error）：脚本自己报错的出错卡有自己的一组按钮（见下面「脚本出错卡」），这里钉的是其余通用失败卡的原行为
      outcome: { kind: 'failed', code: 'worker_error' },
      target: { kind: 'script', script: 'a.py' },
      checks: [],
      requirements: [],
      actions: [action('run'), action('recheck')],
      provider: { plan_id: 'p', attempt_id: 'att-1', attempts: 1, dependency: null },
      remedy,
      ...over,
    }) as unknown as PreparationReport
  const view = (r: PreparationReport, c: Partial<PrepContext> = {}) =>
    prepView({ ...lost, connection: 'ok', report: r } as PrepEntry, { ...ctx, ...c })

  it('ai_fix / connect_ai：主按钮就是「交给 AI 修复」（不再重复摆次按钮）', () => {
    for (const kind of ['ai_fix', 'connect_ai'] as const) {
      const v = view(failed({ kind }))
      expect(v.state).toBe('failed')
      expect(v.primary).toEqual({ kind: 'ai_fix' })
      expect(v.aiFix).toBe(false)
      expect(v.remedy?.kind).toBe(kind)
    }
    expect(t('prep.btn.aiFix', { ns: 'workspace' })).toBe('交给 AI 修复')
  })

  it('revert_ai_edit：一句话说是 AI 改过之后坏的 + 主按钮「回滚 AI 的修改」；AI 次按钮仍在（TVD-H1M5）', () => {
    const v = view(failed({ kind: 'revert_ai_edit', session: 'ai-s1' }))
    expect(v.state).toBe('failed')
    expect(v.sentence.key).toBe('aiEditBroke')
    expect(v.primary).toEqual({ kind: 'revert_ai_edit', session: 'ai-s1' })
    expect(v.aiFix).toBe(true)
    expect(t('prep.line.aiEditBroke', { ns: 'workspace' })).toBe('AI 改过之后运行出错了')
    expect(t('prep.btn.revertAiEdit', { ns: 'workspace' })).toBe('回滚 AI 的修改')
  })

  it('feedback：一句话 + 主按钮「发送」；AI 次按钮照旧在（只有图名归属冲突不摆，见下）', () => {
    const v = view(failed({ kind: 'feedback', tried: ['switch_native'] }))
    expect(v.state).toBe('feedback')
    expect(v.sentence.key).toBe('feedback')
    expect(v.primary).toEqual({ kind: 'feedback' })
    expect(v.aiFix).toBe(true)
    expect(t('prep.line.feedback', { ns: 'workspace' })).toBe('此脚本暂时无法运行，可将问题报告发送给我们。')
  })

  it('装进「你为这个项目选的 Python」：改用户环境，主按钮是逐次确认的「安装」，不走「打开并运行」的自动授权', () => {
    const impactAction = {
      id: 'a-prepare_dependencies',
      kind: 'prepare_dependencies',
      config_revision: 1,
      impact: { installs: ['scipy'], modifies_user_environment: true, target_kind: 'configured_interpreter' },
    }
    const v = view(
      failed(undefined, {
        phase: 'awaiting_confirmation',
        outcome: { kind: 'needs_dependencies', code: 'dependency_preparation_required' },
        requirements: [{ id: 'dependencies', kind: 'dependency_authorization', origin: 'static', code: 'dependency_preparation_required', payload: {} }],
        actions: [impactAction, action('run_when_ready'), action('recheck')],
      }),
    )
    expect(v.primary).toMatchObject({ kind: 'action', action: 'prepare_dependencies' })
    expect(t('prep.install.toConfigured', { ns: 'workspace', module: 'scipy' })).toBe('把 scipy 装到你为这个项目选的 Python 里')
  })

  it('确定的修法（装包 / 选环境 / 转写）：主按钮照旧，AI 次按钮也在', () => {
    const install = view(
      failed({ kind: 'install_packages', packages: ['scipy'], ask: false }, {
        phase: 'awaiting_confirmation',
        outcome: { kind: 'needs_dependencies', code: 'missing_dependency', reason: 'rerun_required' },
        requirements: [{ id: 'd', kind: 'dependency_authorization', origin: 'runtime_missing', code: 'missing_dependency', payload: { module: 'scipy', installable: true } }],
        actions: [action('prepare_dependencies'), action('recheck')],
      }),
    )
    expect(install.state).toBe('deps_runtime')
    expect(install.primary).toMatchObject({ kind: 'action', action: 'prepare_dependencies' })
    expect(install.aiFix).toBe(true)

    const python = view(
      failed({ kind: 'change_python', from: '3.9.1', to: null, env: null }, {
        phase: 'awaiting_confirmation',
        outcome: { kind: 'needs_dependencies', code: 'missing_dependency' },
        requirements: [{ id: 'd', kind: 'dependency_authorization', origin: 'runtime_missing', code: 'missing_dependency', payload: { module: 'mylab', installable: false } }],
        actions: [action('recheck')],
      }),
    )
    expect(python.state).toBe('deps_unknown')
    expect(python.primary).toEqual({ kind: 'pick_environment' })
    expect(python.aiFix).toBe(true)

    const convert = view(
      failed({ kind: 'convert_to_matplotlib', source: 'python' }, {
        phase: 'partial',
        outcome: { kind: 'execution_finished_no_figure', code: 'no_figures_captured_silent' },
        no_figure_hint: { kind: 'raster_script', library: 'pillow', in_project: true, path: 'o.png' },
      }),
    )
    expect(convert.state).toBe('no_figure_raster')
    expect(convert.primary).toMatchObject({ kind: 'convert' })
    expect(convert.aiFix).toBe(true)
  })

  it('只复制现成图片的脚本（TVD-537W）：一句话指向输出的图片，不摆 AI 修复', () => {
    const copied = (remedy: unknown) =>
      view(
        failed(remedy, {
          phase: 'partial',
          outcome: { kind: 'execution_finished_no_figure', code: 'no_figures_captured' },
          no_figure_hint: { kind: 'copied_images', in_project: true, path: 'Figure3.pdf' },
        }),
      )
    // 后端此时不给 remedy；就算老后端给了 ai_fix，这张卡也不摆 AI
    for (const remedy of [null, { kind: 'ai_fix' }]) {
      const v = copied(remedy)
      expect(v.state).toBe('no_figure_copied')
      expect(v.sentence.key).toBe('noFigureCopied')
      expect(v.primary).toEqual({ kind: 'open_assets' })
      expect(v.aiFix).toBe(false)
    }
    // 没有这条提示的「没出图」照旧（AI 主按钮）
    const plain = view(
      failed({ kind: 'ai_fix' }, { phase: 'partial', outcome: { kind: 'execution_finished_no_figure', code: 'no_figures_captured' } }),
    )
    expect(plain.state).toBe('no_figure')
    expect(plain.primary).toEqual({ kind: 'ai_fix' })
    expect(t('prep.line.noFigureCopied', { ns: 'workspace' })).not.toMatch(/[。.]$/)
  })

  describe('装不了的缺包不再以 AI 为主按钮（ADR 0148 修订 2026-11-01）', () => {
    const missing = (remedy: unknown) =>
      failed(remedy, { outcome: { kind: 'failed', code: 'missing_dependency' } })

    it('choose_environment：主按钮「选择运行环境」，AI 退为次入口', () => {
      const v = view(missing({ kind: 'choose_environment' }))
      expect(v.state).toBe('failed')
      expect(v.primary).toEqual({ kind: 'pick_environment' })
      expect(v.aiFix).toBe(true)
    })

    it('没连 AI 也一样：主按钮不是「连接 AI」', () => {
      const v = view(missing({ kind: 'choose_environment' }))
      expect(v.primary?.kind).not.toBe('ai_fix')
    })

    it('其余确实适合 AI 的失败不变（脚本自身报错仍是 AI 主按钮）', () => {
      expect(view(failed({ kind: 'ai_fix' })).primary).toEqual({ kind: 'ai_fix' })
      expect(view(failed({ kind: 'connect_ai' })).primary).toEqual({ kind: 'ai_fix' })
    })
  })

  describe('Python 版本不合：有满足的现成环境就一键改用，没有才进选择器', () => {
    const versionFail = (remedy: unknown) =>
      failed(remedy, { outcome: { kind: 'failed', code: 'project_env_unsupported_python' } })
    const env = { id: 'e1', generation: 'g1', name: 'sci', version: '3.12.4' }

    it('带 env：主按钮 switch_python（只是按钮，不自动切），AI 次入口仍在', () => {
      const v = view(versionFail({ kind: 'change_python', from: '3.9.1', to: '3.12', env }))
      expect(v.primary).toEqual({ kind: 'switch_python', env })
      expect(v.aiFix).toBe(true)
    })

    it('没有候选：主按钮是选择运行环境', () => {
      const v = view(versionFail({ kind: 'change_python', from: '3.9.1', to: '3.12', env: null }))
      expect(v.primary).toEqual({ kind: 'pick_environment' })
    })

    it('没有目标版本（to: null，如写不了缓存之外的无建议情形）不改主按钮', () => {
      const v = view(versionFail({ kind: 'change_python', from: '3.14', to: null, env: null }))
      expect(v.primary).toMatchObject({ kind: 'action', action: 'run' })
    })
  })

  it('switch_native 是静默回退：不摆 AI 次按钮', () => {
    expect(view(failed({ kind: 'switch_native', silent: true })).aiFix).toBe(false)
  })

  it('没有 remedy（老后端 / 认不得的形状）的失败卡也有 AI 次按钮，主按钮照旧', () => {
    for (const bad of [undefined, null, { kind: 'teleport' }]) {
      const v = view(failed(bad))
      expect(v.aiFix).toBe(true)
      expect(v.primary).toMatchObject({ kind: 'action', action: 'run' })
      expect(v.remedy).toBeNull()
    }
  })

  it('读不到数据的卡（missing_data）：主按钮仍是「指认数据」，AI 次按钮也在；教程层里没有', () => {
    const r = failed(undefined, {
      outcome: { kind: 'failed', code: 'missing_input' },
      requirements: [{ id: 'data', kind: 'input_location', code: 'missing_input', origin: 'last_attempt', blocking: false, payload: { script: 'a.py' } }],
    })
    const v = view(r)
    expect(v.state).toBe('missing_data')
    expect(v.primary).toMatchObject({ kind: 'missing_input' })
    expect(v.aiFix).toBe(true)
    expect(view(r, { tutorial: true }).aiFix).toBe(false)
  })

  it('不是失败卡就没有：ready / 运行中 / 成功', () => {
    const ready = { phase: 'ready_to_run', outcome: { kind: 'pending' }, target: { kind: 'script', script: 'a.py' }, checks: [], requirements: [], actions: [action('run')], provider: { plan_id: 'p', attempt_id: null, attempts: 0, dependency: null } } as unknown as PreparationReport
    expect(view(ready).aiFix).toBe(false)
    expect(view({ ...ready, phase: 'running', outcome: { kind: 'running' }, actions: [action('cancel')] } as PreparationReport).aiFix).toBe(false)
    expect(view({ ...ready, phase: 'completed', outcome: { kind: 'succeeded' }, captured: [] } as unknown as PreparationReport).aiFix).toBe(false)
  })

  it('教程层激活：不摆任何 AI 相关按钮，主按钮也不换', () => {
    const v = view(failed({ kind: 'ai_fix' }), { tutorial: true })
    expect(v.aiFix).toBe(false)
    expect(v.primary).toMatchObject({ kind: 'action', action: 'run' })
  })

  it('golden 里每种后端产出的 remedy 前端都能画出一张卡（不抛、有主按钮或明确静默）', () => {
    for (const vec of golden.vectors) {
      const v = view(failed(vec.remedy))
      expect(v.remedy?.kind, vec.name).toBe((vec.remedy as Remedy).kind)
      if (vec.remedy.kind === 'switch_native') expect(v.aiFix).toBe(false)
      else expect(v.aiFix || v.primary?.kind === 'ai_fix', vec.name).toBe(true)
    }
  })

  it('AI 暂时修不了：同一张卡落成「这个问题 AI 暂时还不会修」+ 发送，次按钮不再摆', () => {
    const v = withAiUnavailable(view(failed({ kind: 'ai_fix' })))
    expect(v.state).toBe('ai_unavailable')
    expect(v.sentence.key).toBe('aiUnavailable')
    expect(v.primary).toEqual({ kind: 'feedback' })
    expect(v.aiFix).toBe(false)
    expect(t('prep.line.aiUnavailable', { ns: 'workspace' })).toBe('这个问题 AI 暂时还不会修')
  })
})

describe('失败出口不是死胡同（2026-11-10）', () => {
  const action = (kind: string) => ({ id: `a-${kind}`, kind, config_revision: 1, impact: {} })
  const base = (over: Record<string, unknown> = {}) =>
    ({
      phase: 'action_required',
      // 通用失败码（不是 script_error）：脚本自己报错的出错卡有自己的一组按钮（见下面「脚本出错卡」），这里钉的是其余通用失败卡的原行为
      outcome: { kind: 'failed', code: 'worker_error' },
      target: { kind: 'script', script: 'a.py' },
      checks: [],
      requirements: [],
      actions: [action('run'), action('recheck')],
      provider: { plan_id: 'p', attempt_id: 'att-1', attempts: 1, dependency: null },
      ...over,
    }) as unknown as PreparationReport
  const view = (r: PreparationReport, c: Partial<PrepContext> = {}) =>
    prepView({ ...lost, connection: 'ok', report: r } as PrepEntry, { ...ctx, ...c })
  const send = { canSendReport: true }

  describe('1. 没连 AI（connect_ai）：主按钮是「发送问题报告」，AI 降为次按钮', () => {
    it('发送入口开着：主按钮 feedback / sendUs，AI 次按钮在，remedy 仍是 connect_ai', () => {
      const v = view(base({ remedy: { kind: 'connect_ai' } }), send)
      expect(v.state).toBe('failed')
      expect(v.primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(v.aiFix).toBe(true)
      expect(v.remedy?.kind).toBe('connect_ai')
      expect(t('prep.btn.sendUs', { ns: 'workspace' })).toBe('发送问题报告')
    })
    it('发送入口关着（或没传）：维持原样，主按钮仍是 AI', () => {
      expect(view(base({ remedy: { kind: 'connect_ai' } }), { canSendReport: false }).primary).toEqual({ kind: 'ai_fix' })
      expect(view(base({ remedy: { kind: 'connect_ai' } })).primary).toEqual({ kind: 'ai_fix' })
    })
    it('已连 AI（ai_fix）不变：主按钮仍是 AI', () => {
      const v = view(base({ remedy: { kind: 'ai_fix' } }), send)
      expect(v.primary).toEqual({ kind: 'ai_fix' })
      expect(v.aiFix).toBe(false)
    })
  })

  describe('2. blocked 把后端给的原因当那一句话', () => {
    const blocked = (code: string, reasons: string[] = []) =>
      base({
        outcome: { kind: 'blocked', code },
        checks: [{ id: 'dependencies', status: 'blocked', code, detail: { reasons } }],
        actions: [action('recheck')],
      })
    it('冲突类原因：句子是 dependencyBlocked_*，发送入口开着主按钮退到发送问题报告，不是必败的重新检查', () => {
      const v = view(blocked('dependency_blocked', ['dependency_conflict']), send)
      expect(v.state).toBe('blocked')
      expect(v.sentence.key).toBe('errorText')
      expect(v.sentence.values.textKey).toBe('engine.dependencyBlocked_dependency_conflict')
      expect(v.primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(t(String(v.sentence.values.textKey), { ns: 'errors' })).toContain('依赖声明')
    })
    it('发送入口关着：仍给重新检查（维持原样），但句子已是原因', () => {
      const v = view(blocked('dependency_blocked', ['dependency_conflict']))
      expect(v.sentence.key).toBe('errorText')
      expect(v.primary).toMatchObject({ kind: 'action', action: 'recheck' })
    })
    it('有出路的原因：声明里有装不了的几行 -> 换用我的 Python；目标环境检查不了 -> 打开设置', () => {
      expect(view(blocked('dependency_blocked', ['dependency_declaration_unsupported']), send).primary).toEqual({ kind: 'pick_environment' })
      expect(view(blocked('dependency_blocked', ['dependency_target_unavailable']), send).primary).toEqual({ kind: 'open_environment' })
    })
    it('有出路的原因不被 remedy 换成 AI 主按钮（AI 仍是次按钮）', () => {
      const v = view({ ...blocked('dependency_blocked', ['dependency_declaration_unsupported']), remedy: { kind: 'ai_fix' } } as PreparationReport, send)
      expect(v.primary).toEqual({ kind: 'pick_environment' })
      expect(v.aiFix).toBe(true)
    })
    it('原因认不出：笼统的「现在还不能运行」照旧', () => {
      const v = view(blocked('dependency_blocked', ['something_new']), send)
      expect(v.sentence.key).toBe('blocked')
    })
  })

  describe('3. 跑完没出图 + 缺数据：走与 missing_data 相同的指认出口', () => {
    const noFigure = (over: Record<string, unknown> = {}) =>
      base({
        phase: 'partial',
        outcome: { kind: 'execution_finished_no_figure', code: 'no_figures_captured' },
        requirements: [{ id: 'data', kind: 'input_location', code: 'missing_input', origin: 'last_attempt', blocking: false, payload: { script: 'a.py', requested: null, others: [] } }],
        ...over,
      })
    it('有 input_location：missing_data 卡 + 指认数据，AI 次按钮在', () => {
      const v = view(noFigure({ remedy: { kind: 'connect_ai' } }), send)
      expect(v.state).toBe('missing_data')
      expect(v.primary).toMatchObject({ kind: 'missing_input' })
      expect(v.aiFix).toBe(true)
    })
    it('没有 input_location：仍是「跑完了，没有出图」', () => {
      expect(view(noFigure({ requirements: [] })).state).toBe('no_figure')
    })
    it('只复制现成图片的判断优先（#1823 不回退）', () => {
      const v = view(noFigure({ no_figure_hint: { kind: 'copied_images', in_project: true, path: 'F.pdf' } }))
      expect(v.state).toBe('no_figure_copied')
    })
  })

  describe('4. 图名归属冲突：保留「打开接入中心」，不摆 AI', () => {
    const conflict = base({
      phase: 'partial',
      outcome: { kind: 'failed', code: 'multiple_stem_conflict' },
      remedy: { kind: 'feedback', tried: [] },
    })
    it('主按钮仍是打开接入中心，没有 AI 次按钮', () => {
      const v = view(conflict, send)
      expect(v.state).toBe('not_registered')
      expect(v.primary).toEqual({ kind: 'open_registry' })
      expect(v.aiFix).toBe(false)
    })
  })

  describe('5. 必败的「再试一次」改成发送问题报告', () => {
    const cacheDenied = (switchTo?: string) =>
      base({
        outcome: { kind: 'failed', code: 'interpreter_cache_denied' },
        result: { error: { code: 'interpreter_cache_denied', params: switchTo ? { switch: switchTo } : {} } },
        remedy: { kind: 'change_python', from: '3.9', to: null, env: null },
      })
    it('interpreter_cache_denied 后端没给 switch：发送入口开着 -> 发送问题报告', () => {
      expect(view(cacheDenied(), send).primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(view(cacheDenied()).primary).toMatchObject({ kind: 'action', action: 'run' })
    })
    it('给了 switch 仍是「改用自带的 Python」', () => {
      expect(view(cacheDenied('global'), send).primary).toEqual({ kind: 'use_builtin_python', scope: 'global' })
    })
    // TVD-4H2M：Windows 的系统安全策略拦下编译扩展——与 interpreter_cache_denied 同一条出口，只说那一句，不摆 AI 入口
    const policyBlocked = (params: Record<string, string>) =>
      base({
        outcome: { kind: 'failed', code: 'module_blocked_by_os_policy' },
        result: { error: { code: 'module_blocked_by_os_policy', message: 'x', traceback: 'ImportError: DLL load failed', params } },
        remedy: { kind: 'change_python', from: '3.12', to: null, env: null },
      })
    it('module_blocked_by_os_policy：一句话按策略与模块名选句，给了 switch 是「改用自带的 Python」，没有 AI 次入口', () => {
      const v = view(policyBlocked({ policy: 'app_control', winerror: '4551', module: 'pandas', switch: 'project' }), send)
      expect(v.state).toBe('os_policy')
      expect(v.sentence.key).toBe('errorText')
      expect(v.sentence.values.textKey).toBe('backend.module_blocked_by_os_policy_module')
      expect(v.primary).toEqual({ kind: 'use_builtin_python', scope: 'project' })
      expect(v.aiFix).toBe(false)
      const line = t(String(v.sentence.values.textKey), { ns: 'errors', ...v.sentence.values })
      expect(line).toContain('pandas')
      expect(line).not.toContain('{{')
    })
    it('module_blocked_by_os_policy 失败的就是自带解释器（没有 switch）：发送问题报告；组策略、没有模块名各用自己那句', () => {
      const v = view(policyBlocked({ policy: 'group_policy', winerror: '1260' }), send)
      expect(v.primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(v.sentence.values.textKey).toBe('backend.module_blocked_by_os_policy_group')
      expect(v.aiFix).toBe(false)
      const fb = view({ ...policyBlocked({ policy: 'app_control', winerror: '4551' }), remedy: { kind: 'feedback', tried: ['change_python'] } }, send)
      expect(fb.primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(fb.sentence.values.textKey).toBe('backend.module_blocked_by_os_policy')
      expect(fb.aiFix).toBe(false)
    })
    it('change_python 但没有目标版本：发送问题报告；没有入口时不动', () => {
      const r = base({ outcome: { kind: 'failed', code: 'python_out_of_range' }, remedy: { kind: 'change_python', from: '3.14', to: null, env: null } })
      expect(view(r, send).primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(view(r).primary).toMatchObject({ kind: 'action', action: 'run' })
    })
  })

  describe('6. 失败码自己的人话当那一句话，原始报错留在详情', () => {
    const withCode = (code: string, over: Record<string, unknown> = {}) =>
      base({
        outcome: { kind: 'failed', code },
        result: { error: { code, message: 'x', traceback: 'Traceback\nPermissionError: [Errno 13]', params: {} } },
        ...over,
      })
    it.each(['output_folder_read_only', 'script_exited', 'import_folder_unreadable'])('%s -> errorText', (code) => {
      const v = view(withCode(code))
      expect(v.state).toBe('failed')
      expect(v.sentence.key).toBe('errorText')
      expect(v.sentence.values.textKey).toBe(`backend.${code}`)
      expect(t(`backend.${code}`, { ns: 'errors', product: 'T', error: 'SystemExit: 1', folder: 'D' })).not.toMatch(/^backend\./)
    })
    it('输出文件夹没写权限：重试没用，发送入口开着主按钮是发送问题报告', () => {
      expect(view(withCode('output_folder_read_only'), send).primary).toEqual({ kind: 'feedback', label: 'sendUs' })
      expect(view(withCode('output_folder_read_only')).primary).toMatchObject({ action: 'run' })
    })
    it('Windows 有修复令牌的 import_folder_unreadable 仍是修复权限', () => {
      const v = view(withCode('import_folder_unreadable', { result: { error: { code: 'import_folder_unreadable', params: { repair_token: 'tok', folder: 'D' } } } }))
      expect(v.state).toBe('folder_unreadable')
    })
  })
})

describe('设置里固定的 Python 缺组件：列出缺哪些（QA-WIN-12）', () => {
  const pinned = (payload: Record<string, unknown>) =>
    prepView(
      {
        ...lost,
        connection: 'ok',
        report: {
          phase: 'action_required',
          outcome: { kind: 'blocked', code: 'dependency_interpreter_pinned' },
          target: { kind: 'script', script: 'a.py' },
          checks: [],
          requirements: [{ id: 'dependencies', kind: 'dependency_pinned', code: 'dependency_interpreter_pinned', payload }],
          actions: [],
        } as unknown as PreparationReport,
      } as PrepEntry,
      ctx,
    )

  it('后端给了缺的模块名：一行里带上名字', () => {
    const v = pinned({ source: 'settings', missing: ['scipy', 'seaborn'] })
    expect(v.state).toBe('deps_pinned')
    expect(v.sentence.key).toBe('envLockedMissing')
    const line = t('prep.line.envLockedMissing', { ns: 'workspace', ...v.sentence.values })
    expect(line).toContain('scipy')
    expect(line).toContain('seaborn')
  })

  it('后端没量到：保持原来那一句，不硬造', () => {
    expect(pinned({ source: 'settings' }).sentence.key).toBe('envLocked')
    expect(pinned({ source: 'settings', missing: [] }).sentence.key).toBe('envLocked')
  })
})

describe('只定义了画图函数的库模块（TVD-Y5JF）：指向调用它的入口脚本，不先装依赖、不代用户运行、不摆 AI', () => {
  const action = (kind: string) => ({ id: `a-${kind}`, kind, config_revision: 1, impact: {} })
  const inside = { path: '/r/draw_all.py', in_project: true, direct: true, open_root: '/r', open_script: 'tools/draw_all.py', script: 'tools/draw_all.py' }
  const outside = { path: '/repo/draw.py', in_project: false, direct: true, open_root: '/repo', open_script: 'draw.py' }
  const lib = (entries: unknown[], complete = true) => ({
    id: 'entry',
    kind: 'library_module',
    code: 'script_is_library',
    blocking: false,
    payload: { entries, complete, scope: 'repo' },
  })
  const report = (over: Record<string, unknown> = {}) =>
    ({
      phase: 'ready_to_run',
      outcome: { kind: 'pending' },
      target: { kind: 'script', script: 'plot_helpers.py' },
      checks: [],
      requirements: [lib([inside])],
      actions: [action('run_when_ready'), action('recheck')],
      provider: { plan_id: 'p', attempt_id: null, attempts: 0, dependency: null },
      ...over,
    }) as unknown as PreparationReport
  const view = (r: PreparationReport) => prepView({ ...lost, connection: 'ok', report: r } as PrepEntry, ctx)

  it('可以运行时：主按钮是「运行它」，「仍然运行」作次按钮；不是 ready（打开并运行入口不会代认领）', () => {
    const v = view(report())
    expect(v.state).toBe('library_module')
    expect(v.state).not.toBe('ready')
    expect(v.sentence).toEqual({ key: 'libraryEntry', values: { script: 'plot_helpers.py', entry: 'draw_all.py' } })
    expect(v.primary).toEqual({ kind: 'run_entry', entry: inside })
    expect(v.secondary).toEqual({ kind: 'action', action: 'run_when_ready', label: 'runAnyway' })
    expect(v.aiFix).toBe(false)
  })

  it('入口在项目外：换那一句（说出它在项目外）', () => {
    const v = view(report({ requirements: [lib([outside])] }))
    expect(v.sentence.key).toBe('libraryEntryOutside')
    expect(v.primary).toEqual({ kind: 'run_entry', entry: outside })
  })

  it('还要装依赖时：库模块的卡排在安装前面', () => {
    const v = view(
      report({
        phase: 'awaiting_confirmation',
        outcome: { kind: 'needs_input', code: 'dependency_preparation_required' },
        requirements: [{ id: 'dependencies', kind: 'dependency_authorization', code: 'x', payload: null }, lib([inside])],
        actions: [action('prepare_dependencies'), action('run_when_ready')],
      }),
    )
    expect(v.state).toBe('library_module')
  })

  it('跑完没出图：同一张卡，不是「没出图」+ AI 修复', () => {
    const v = view(
      report({
        phase: 'partial',
        outcome: { kind: 'execution_finished_no_figure', code: 'no_figures_captured_silent' },
        actions: [action('run'), action('recheck')],
        remedy: null,
      }),
    )
    expect(v.state).toBe('library_module')
    expect(v.aiFix).toBe(false)
  })

  it('一个入口都没找到：只说这一句，主按钮仍是运行', () => {
    const v = view(report({ requirements: [lib([])] }))
    expect(v.state).toBe('library_module_none')
    expect(v.sentence.key).toBe('libraryNone')
    expect(v.primary).toEqual({ kind: 'action', action: 'run_when_ready', label: 'runAnyway' })
  })

  it('用户已经点了「仍然运行」、意图在等运行目录的回答：让位给运行目录卡（不盖住它）', () => {
    const v = view(
      report({
        phase: 'awaiting_configuration',
        outcome: { kind: 'needs_input', code: 'workdir_confirmation_required' },
        requirements: [
          { id: 'workdir', kind: 'workdir_choice', code: 'workdir_confirmation_required', payload: { recommended: 'project', options: [], conflicts: [], reads: [] } },
          lib([inside]),
        ],
        actions: [action('recheck')],
        intent: { id: 'i1', status: 'active', reason: '', waiting_on: 'workdir', steps: 0, max_steps: 2, expires_at: 0, attempt_id: null, transferred: false },
      }),
    )
    expect(v.state).toBe('workdir')
  })

  it('跑到一半才发现缺包（runtime_missing）：让位给装包卡', () => {
    const v = view(
      report({
        phase: 'awaiting_confirmation',
        outcome: { kind: 'needs_dependencies', code: 'missing_dependency' },
        requirements: [
          { id: 'dependencies', kind: 'dependency_authorization', origin: 'runtime_missing', code: 'missing_dependency', payload: { module: 'scipy', installable: true } },
          lib([]),
        ],
        actions: [action('prepare_dependencies'), action('recheck')],
      }),
    )
    expect(v.state).toBe('deps_runtime')
  })

  it('「仍然运行」的意图因为要改用户自己的环境被撤回（revoked）：让位给逐次确认的安装卡（Codex #1940 P1）', () => {
    const v = view(
      report({
        phase: 'awaiting_confirmation',
        outcome: { kind: 'pending' },
        requirements: [{ id: 'dependencies', kind: 'dependency_authorization', code: 'x', payload: null }, lib([inside])],
        actions: [action('prepare_dependencies'), action('recheck')],
        intent: { id: 'i1', status: 'revoked', reason: 'outside_grant', waiting_on: '', steps: 0, max_steps: 2, expires_at: 0, attempt_id: null, transferred: false },
      }),
    )
    expect(v.state).toBe('deps')
  })

  it('有可确认的依赖来源：确认包名那张卡排在库模块卡前面（Codex #1940）', () => {
    const v = view(
      report({
        checks: [{ id: 'dependencies', status: 'ok', detail: { origins: { count: 1, confirmable: 1, by_reason: {} } } }],
      }),
    )
    expect(v.state).toBe('origin_confirm')
  })

  it('必填参数没填齐：库模块卡同样换成参数卡（Codex #1940）', () => {
    const v = prepView({ ...lost, connection: 'ok', report: report() } as PrepEntry, { ...ctx, missingArgs: 1 })
    expect(v.state).toBe('args')
  })

  it('此刻没有可运行的动作（解释器被固定）：没找到入口的那张卡主按钮也不为空', () => {
    const v = view(
      report({
        phase: 'action_required',
        outcome: { kind: 'blocked', code: 'dependency_interpreter_pinned' },
        requirements: [lib([])],
        actions: [action('recheck')],
      }),
    )
    expect(v.state).toBe('library_module_none')
    expect(v.primary).toEqual({ kind: 'dismiss' })
  })

  it('文案一句话、不甩代码', () => {
    for (const key of ['libraryEntry', 'libraryEntryOutside', 'libraryNone']) {
      const s = t(`prep.line.${key}`, { ns: 'workspace', script: 'a.py', entry: 'b.py' })
      expect(s).not.toMatch(/[。.]$/)
      expect(s).not.toMatch(/library|import|__main__/)
    }
  })
})

describe('脚本出错卡（UX 3.1）：script_error 的通用失败卡按 remedy 重排按钮，只翻译 remedy', () => {
  const action = (kind: string) => ({ id: `a-${kind}`, kind, config_revision: 1, impact: {} })
  const scriptError = (remedy: unknown, params?: Record<string, unknown>, over: Record<string, unknown> = {}) =>
    ({
      phase: 'action_required',
      outcome: { kind: 'failed', code: 'script_error' },
      target: { kind: 'script', script: 'scripts/fig8_broken.py' },
      checks: [],
      requirements: [],
      actions: [action('run_when_ready'), action('recheck')],
      provider: { plan_id: 'p', attempt_id: 'att-1', attempts: 1, dependency: null },
      result: { status: 'failed', error: { code: 'script_error', message: 'NameError', ...(params ? { params } : {}) } },
      remedy,
      ...over,
    }) as unknown as PreparationReport
  const view = (r: PreparationReport, c: Partial<PrepContext> = {}) =>
    prepView({ ...lost, connection: 'ok', report: r } as PrepEntry, { ...ctx, ...c })
  const retry = { kind: 'action', action: 'run_when_ready', label: 'rerun' }
  const copy = { kind: 'copy_fix' }
  const handOff = { kind: 'ai_fix', label: 'handOff' }
  const connect = { kind: 'ai_fix', label: 'connect' }
  const slots = (v: ReturnType<typeof view>) => [v.primary, v.secondary, v.third]

  it('ai_fix：主按钮「交给 AI 修复」，次按钮「复制修复说明」，没有第三项', () => {
    const v = view(scriptError({ kind: 'ai_fix' }))
    expect(v.state).toBe('failed')
    expect(slots(v)).toEqual([handOff, copy, null])
    expect(v.aiFix).toBe(false)
    expect(v.ghost).toBeNull()
    expect(v.remedy?.kind).toBe('ai_fix')
  })

  it('connect_ai：主按钮「复制修复说明」，次按钮「连接 AI…」，第三项「重新运行」（不再是「发给我们看看」）', () => {
    for (const canSendReport of [true, false]) {
      const v = view(scriptError({ kind: 'connect_ai' }), { canSendReport })
      expect(slots(v)).toEqual([copy, connect, retry])
      expect(v.remedy?.kind).toBe('connect_ai')
    }
  })

  it('revert_ai_edit：主按钮仍是「回滚 AI 的修改」，次按钮「交给 AI 修复」，第三项「复制修复说明」；原因句是 AI 改过之后', () => {
    const v = view(scriptError({ kind: 'revert_ai_edit', session: 'ai-s1' }))
    expect(slots(v)).toEqual([{ kind: 'revert_ai_edit', session: 'ai-s1' }, handOff, copy])
    expect(v.scriptError?.reason).toEqual({ ns: 'workspace', key: 'prep.line.aiEditBroke', values: {} })
  })

  it('feedback：AI 入口照旧在（ADR 0148）——未连 AI 同 connect_ai，已连 AI 同 ai_fix；发送入口留在技术详情；data-prep-state 仍是 feedback', () => {
    const off = view(scriptError({ kind: 'feedback', tried: ['switch_native'] }), { aiConnected: false })
    expect(off.state).toBe('feedback')
    expect(slots(off)).toEqual([copy, connect, retry])
    const on = view(scriptError({ kind: 'feedback', tried: ['switch_native'] }), { aiConnected: true })
    expect(on.state).toBe('feedback')
    expect(slots(on)).toEqual([handOff, copy, retry])
  })

  it('复制之后：主位是「复制修复说明」的两种换成「重新运行」，原次按钮退到第三项；ai_fix / revert_ai_edit 的主按钮不动', () => {
    expect(slots(view(scriptError({ kind: 'connect_ai' }), { fixCopied: true }))).toEqual([retry, null, connect])
    expect(slots(view(scriptError({ kind: 'feedback', tried: [] }), { fixCopied: true }))).toEqual([retry, null, connect])
    expect(slots(view(scriptError({ kind: 'ai_fix' }), { fixCopied: true }))).toEqual([handOff, copy, null])
    expect(view(scriptError({ kind: 'ai_fix' }), { fixCopied: true }).scriptError?.copied).toBe(true)
    // 没有「重新运行」可认领时不把主位换空：复制按钮留着（就地显示「已复制」）
    const noRun = scriptError({ kind: 'connect_ai' }, undefined, { actions: [] })
    expect(slots(view(noRun, { fixCopied: true }))).toEqual([copy, connect, null])
  })

  it('原因句按异常类型 + 行号查表；缺行号用无行号变体，不会出现「第 null 行」；未知类型 / 无字段用通用句', () => {
    const reason = (params?: Record<string, unknown>) => view(scriptError({ kind: 'ai_fix' }, params)).scriptError!.reason
    expect(reason({ exception: 'NameError', line: '6' })).toEqual({ ns: 'errors', key: 'scriptError.nameError', values: { line: 6 } })
    expect(reason({ exception: 'IndentationError', line: '3' }).key).toBe('scriptError.syntaxError')
    expect(reason({ exception: 'KeyError', line: '3' }).key).toBe('scriptError.itemError')
    expect(reason({ exception: 'NameError' })).toEqual({ ns: 'errors', key: 'scriptError.nameError_noLine', values: {} })
    expect(reason({ exception: 'NameError', line: 'null' }).key).toBe('scriptError.nameError_noLine')
    expect(reason({ exception: 'MyOwnError', line: '9' })).toEqual({ ns: 'errors', key: 'scriptError.other', values: {} })
    expect(reason(undefined)).toEqual({ ns: 'errors', key: 'scriptError.other', values: {} })
    expect(t('scriptError.nameError', { ns: 'errors', line: 6 })).toBe('脚本第 6 行引用了尚未定义的名称。')
    expect(t('scriptError.nameError_noLine', { ns: 'errors' })).not.toMatch(/null|undefined|\{\{/)
  })

  it('范围：只有 script_error；其余失败码与其余 remedy 的卡片行为不变，教程层不动', () => {
    const other = scriptError({ kind: 'ai_fix' }, undefined, { outcome: { kind: 'failed', code: 'worker_error' }, result: { status: 'failed', error: { code: 'worker_error' } } })
    expect(view(other).scriptError).toBeNull()
    expect(view(other).primary).toEqual({ kind: 'ai_fix' })
    for (const remedy of [
      { kind: 'install_packages', packages: ['x'] },
      { kind: 'change_python', from: '3.9', to: null, env: null },
      { kind: 'switch_native' },
    ]) {
      expect(view(scriptError(remedy)).scriptError, JSON.stringify(remedy)).toBeNull()
    }
    expect(view(scriptError({ kind: 'ai_fix' }), { tutorial: true }).scriptError).toBeNull()
    // 没有 remedy（老后端）：保持原来的通用失败卡
    expect(view(scriptError(undefined)).scriptError).toBeNull()
  })

  it('golden 里每种后端产出的 remedy 前端都能画出一张脚本出错卡（不抛；闭集外的 remedy 不套新排布）', () => {
    for (const vec of golden.vectors as { name: string; remedy: Remedy | null }[]) {
      const v = view(scriptError(vec.remedy))
      expect(v.remedy?.kind ?? null, vec.name).toBe(vec.remedy?.kind ?? null)
      if (v.scriptError) expect(['ai_fix', 'connect_ai', 'revert_ai_edit', 'feedback'], vec.name).toContain(vec.remedy?.kind)
    }
  })
})

describe('缺少组件卡（UX 4）：一张卡点名装什么、主按钮「安装并运行」、安装中一行进度', () => {
  const action = (kind: string, impact: Record<string, unknown> = {}) => ({ id: `a-${kind}`, kind, config_revision: 1, impact })
  const deps = (installs: string[] | undefined, over: Record<string, unknown> = {}) =>
    ({
      phase: 'awaiting_confirmation',
      outcome: { kind: 'pending' },
      target: { kind: 'script', script: 'scripts/fig6_umap.py' },
      checks: [],
      requirements: [{ id: 'dependencies', kind: 'dependency_authorization', code: 'dependency_preparation_required', payload: {} }],
      actions: [action('prepare_dependencies', installs ? { installs } : {}), action('run_when_ready'), action('recheck')],
      ...over,
    }) as unknown as PreparationReport
  const view = (r: PreparationReport, c: Partial<PrepContext> = {}) =>
    prepView({ ...lost, connection: 'ok', report: r } as PrepEntry, { ...ctx, ...c })
  const title = (v: ReturnType<typeof view>) => t(`prep.line.${v.sentence.key}`, { ns: 'workspace', ...v.sentence.values })

  it('一个包：「{脚本} 需要安装 {包}」，脚本名去掉目录与扩展名、包名去掉版本限定', () => {
    const v = view(deps(['umap-learn>=0.5']))
    expect(v.state).toBe('deps')
    expect(title(v)).toBe('fig6_umap 需要安装 umap-learn')
    expect(v.primary).toEqual({ kind: 'action', action: 'run_when_ready', label: 'installRun' })
    expect(v.ghost).toBe('later')
  })

  it('多个包：「{脚本} 需要安装 {第一个} 等 {N} 个组件」', () => {
    expect(title(view(deps(['umap-learn', 'pynndescent', 'numba'])))).toBe('fig6_umap 需要安装 umap-learn 等 3 个组件')
  })

  it('影响摘要里没有包名（只装运行组件 / 老后端）：退回不带包名的一句，不编造', () => {
    const v = view(deps(undefined))
    expect(v.sentence.key).toBe('install')
    expect(title(v)).toBe('需要先安装所需组件')
  })

  it('英文界面的标题与按钮', () => {
    expect(t('prep.line.installOne', { ns: 'workspace', lng: 'en-US', name: 'fig6_umap', package: 'umap-learn' })).toBe('fig6_umap needs umap-learn to be installed')
    expect(t('prep.btn.installRun', { ns: 'workspace', lng: 'en-US' })).toBe('Install and run')
  })

  it('安装中：「正在安装 {包}…」+ 取消；包名取自依赖授权载荷里的影响摘要（动作只剩取消）', () => {
    const r = {
      phase: 'preparing_environment',
      outcome: { kind: 'running' },
      target: { kind: 'script', script: 'fig6_umap.py' },
      checks: [],
      requirements: [
        { id: 'dependencies', kind: 'dependency_authorization', code: 'dependency_preparation_required', payload: { impact: { installs: ['umap-learn'] } } },
      ],
      actions: [action('cancel')],
    } as unknown as PreparationReport
    const v = view(r)
    expect(v.state).toBe('preparing')
    expect(v.slot).toBe('installing')
    expect(v.ghost).toBe('cancel')
    expect(v.primary).toBeNull() // 只留「取消」，不摆「放到后台」
    expect(title(v)).toBe('正在安装 umap-learn…')
    // 没有包名（换版本 / 没有授权载荷）：仍是原来的「正在安装…」+ 停止
    const bare = view({ ...r, requirements: [] } as PreparationReport)
    expect(bare.slot).toBe('progress')
    expect(bare.ghost).toBe('stop')
  })
})
