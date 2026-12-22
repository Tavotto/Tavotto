import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, startApp, test } from './fixtures'
import { openScanResultsFromPalette, card, expectPageNotShifted, openDetails, pill, primary, workPanelRect } from './prepCard'

/**
 * 准备引导卡（T13b，取代 T09 的准备面板；ADR 0116）——真后端、真 worker、真浏览器，待测项目开始时**只有脚本与数据**（没有图、没有注册表）。
 *
 * 判据的主语是脚本自己写在项目**之外**的运行日志（每次执行一行 start、跑完一行 done）：执行了几次、拿到的 argv /
 * 数据 / input 回答是什么——不是界面上的 toast，也不是 store 里的期望值。
 *
 *   1. 首跑闭环：打开项目 → 页面不下移、右下引导卡自动弹出（弹出时不建会话）→ 打开并运行（V2 PR4：检查完，只有卡片会说「可以运行」才代认领
 *      run_when_ready；这里要先选运行目录，所以停在目录卡上）→ 卡里选目录（推荐项预选）→ 自动续跑（ADR 0239 D3）→ 运行时 input
 *      在卡里答 → 自动进入编辑（卡片收起、图内元素可见）——全程执行恰好 1 次；
 *   2. 恢复：收起卡片 → 同一问由原对话框接着问；取报告的 HTTP 断开而后台照跑 → 只标「连不上」、不标失败、不重提交，
 *      恢复后读到真实终局；应用重启 → 旧会话 404 → 重建只读检查、不自动重跑；明确停止 → 本会话新建的会话当场关掉。
 *
 * 全程不联网；项目、日志、闸门文件都在临时目录。
 */


interface Run {
  event: 'start' | 'gate' | 'done'
  argv?: string[]
  values?: number[]
  choice?: string
}

const runs = (log: string): Run[] =>
  existsSync(log)
    ? readFileSync(log, 'utf-8')
        .split('\n')
        .filter(Boolean)
        .map((l) => JSON.parse(l) as Run)
    : []
const starts = (log: string) => runs(log).filter((r) => r.event === 'start').length

/**
 * 脚本：读项目根下的 `data/values.txt`（脚本在 tools/ 下 → 首开要先选运行目录），可选 `--scale`，运行时 input
 * 选顺序，闸门文件存在时停住（给「后台还在跑」留出可控的窗口），图名运行后才知道（`curve_<choice>`）。
 */
function script(log: string, hold: string, readsData: boolean, twin = false): string {
  return [
    'import json, os, sys, time',
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    '',
    `LOG = ${JSON.stringify(log)}`,
    `HOLD = ${JSON.stringify(hold)}`,
    '',
    'def note(event, **kw):',
    '    with open(LOG, "a", encoding="utf-8") as f:',
    '        f.write(json.dumps({"event": event, **kw}) + "\\n")',
    '',
    'def main():',
    '    note("start", argv=sys.argv[1:])',
    '    scale = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0',
    readsData
      ? '    values = [float(x) for x in open("data/values.txt", encoding="utf-8").read().split()]'
      : '    values = [1.0, 2.0, 3.0]',
    '    print("1) as is")',
    '    print("2) reversed")',
    '    choice = input("order: ").strip()',
    '    if choice == "2":',
    '        values = values[::-1]',
    '    note("gate")  # input 已答完，接下来停在闸门上：测试以此判「脚本真的停在闸门上」',
    '    deadline = time.time() + 90',
    '    while os.path.exists(HOLD) and time.time() < deadline:',
    '        time.sleep(0.1)',
    '    fig, ax = plt.subplots(figsize=(3, 2))',
    '    ax.plot(range(len(values)), [v * scale for v in values])',
    '    fig.savefig("curve_" + choice + ".pdf")',
    ...(twin
      ? [
          '    fig2, ax2 = plt.subplots(figsize=(3, 2))',
          '    ax2.plot(range(len(values)), values)',
          '    fig2.savefig("curve2_" + choice + ".pdf")',
        ]
      : []),
    '    note("done", argv=sys.argv[1:], values=values, choice=choice)',
    '',
    'if __name__ == "__main__":',
    '    main()',
    '',
  ].join('\n')
}

test('首跑闭环：只有脚本与数据 → 欢迎状态列出它、卡不自动弹，从「显示项目检查结果」打开 → 页面不下移 → 打开并运行、卡里选目录、答 input → 自动进入编辑，执行恰好一次', async ({
  app,
  page,
}) => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-prep-'))
  const project = path.join(root, '项目 一')
  const log = path.join(root, 'runs.jsonl')
  mkdirSync(path.join(project, 'tools'), { recursive: true })
  mkdirSync(path.join(project, 'data'), { recursive: true })
  writeFileSync(path.join(project, 'tools', 'plot.py'), script(log, path.join(root, 'HOLD'), true), 'utf-8')
  writeFileSync(path.join(project, 'data', 'values.txt'), '3 1 4\n', 'utf-8')
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    const sessions: string[] = []
    page.on('request', (r) => {
      if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/engine/preparation-sessions') sessions.push(r.url())
    })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-work-panel]')).toBeVisible({ timeout: 30_000 })
    const before = await workPanelRect(page)

    // 导入即扫描发现了绘图脚本：空画布中央的欢迎状态已经列出它，右下角的卡不再自动弹出（两处不叠在一起）；
    // 扫描结果从命令面板「显示项目检查结果」进入：页面不下移（工作面板不动）；打开时**不建会话**（扫描零执行）
    await openScanResultsFromPalette(page)
    await expect(card(page)).toHaveAttribute('data-prep-state', 'discover', { timeout: 30_000 })
    expect(await workPanelRect(page)).toEqual(before)
    await expect(card(page).locator('[data-prep-line]')).toHaveText('找到绘图脚本 tools/plot.py')
    await expectPageNotShifted(page)
    expect(sessions).toEqual([])
    await expect(page.locator('[data-project-scan]')).toHaveCount(0) // 顶部检查条已经没有了

    // 打开并运行：数据只在项目根找得到 → 卡里先问运行目录（推荐项预选）；问的时候脚本还没执行，也没有认领任何动作
    await primary(page).click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'workdir', { timeout: 60_000 })
    expect(starts(log)).toBe(0) // 检查不执行
    await expect(card(page)).toHaveAttribute('data-prep-phase', 'awaiting_configuration')
    await expect(card(page).locator('[data-workdir-option="project_root"] input')).toBeChecked()
    await expect(primary(page)).toHaveText('用项目根目录')
    await primary(page).click()
    // 回答运行目录 = 继续这次「打开并运行」（ADR 0239 D3）：检查完前端自动认领 run_when_ready，不再停在「可以运行了」再点一次；
    // 运行时 input 在卡里答（同一请求只有一个展示面：原对话框不出现）
    await expect(page.locator('[data-dialog="workdir-confirm"]')).toHaveCount(0)
    await expect(card(page)).toHaveAttribute('data-prep-state', 'input', { timeout: 120_000 })
    await expect(page.locator('[data-dialog="script-input"]')).toHaveCount(0)
    await expectPageNotShifted(page)
    const form = card(page).locator('[data-prep-input]')
    await expect(form.locator('[data-script-input-output]')).toContainText('2) reversed')
    await form.locator('[data-script-input-answer]').fill('2')
    await primary(page).click() // 回答

    // 画好了：一张图 → 自动进入编辑（不需要再点「进入编辑」），卡片随即收起
    await expect(card(page)).toHaveCount(0, { timeout: 120_000 })
    await expect(pill(page)).toHaveCount(0)
    await expect(page.locator('[data-element-svg] svg').first()).toBeVisible({ timeout: 120_000 })

    // 真值：恰好执行一次，无参数，数据是项目根那份（倒序），回答是卡里那一个
    await page.waitForTimeout(1500)
    const all = runs(log)
    expect(all.filter((r) => r.event === 'start')).toEqual([{ event: 'start', argv: [] }])
    expect(all.filter((r) => r.event === 'done')).toEqual([{ event: 'done', argv: [], values: [4, 1, 3], choice: '2' }])
    expect(sessions).toHaveLength(1) // 一个会话走完：没有为「运行」「进入编辑」再建会话
    await expectPageNotShifted(page)
  } finally {
    // 先等应用真正退出再删目录：Windows 上 worker 还握着项目目录时 rmSync 会 EBUSY；清理报错不许盖住主失败
    await a?.stop().catch(() => undefined)
    try {
      rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
    } catch (err) {
      console.warn(`cleanup failed: ${String(err)}`)
    }
  }
})

test('恢复：收起卡片换展示面、HTTP 断开后台照跑、应用重启不重跑、明确停止只关自己的会话', async ({ app, page }) => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-prep-r-'))
  const project = path.join(root, 'proj')
  const log = path.join(root, 'runs.jsonl')
  const hold = path.join(root, 'HOLD')
  mkdirSync(project, { recursive: true })
  // 两张图：单张图在「打开并运行」之后会自动进入编辑、卡片收起（V2 PR4）；这条用例要看卡片在失联 / 重启之后的各个状态，所以让它停在「画好了」上
  writeFileSync(path.join(project, 'hold.py'), script(log, hold, false, true), 'utf-8')
  let second: Awaited<ReturnType<typeof startApp>> | null = null
  try {
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)

    // 素材库脚本行的 ▶ 就是「打开并运行」：同一张卡，点一次就检查并认领（V2 PR4），脚本跑到 input() 停住
    writeFileSync(hold, 'hold')
    const run = page.locator('[data-script-run="hold.py"]')
    await expect(run).toBeVisible({ timeout: 30_000 })
    await run.click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'input', { timeout: 120_000 })

    // 收起卡片只换展示面：同一问由原对话框接着问，脚本不被取消
    await card(page).locator('[data-prep-close]').click()
    await expect(card(page)).toHaveCount(0)
    const dialog = page.locator('[data-dialog="script-input"]')
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('[data-script-input-prompt]')).toHaveText('order: ')
    await dialog.locator('[data-script-input-answer]').fill('1')
    await dialog.locator('[data-script-input-submit]').click()
    await expect(dialog).toHaveCount(0)

    // 脚本此刻停在闸门上（后台还在跑）：从脚本行的状态回到卡片；「放到后台」缩成角标、再点开
    await page.locator('[data-script-row="hold.py"] [data-script-prep-status]').click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'running', { timeout: 30_000 })
    await expect(primary(page)).toHaveAttribute('data-prep-primary', 'background')
    await primary(page).click()
    await expect(pill(page)).toHaveAttribute('data-prep-state', 'running')
    await pill(page).locator('[data-prep-pill-open]').click()
    const sid = await card(page).getAttribute('data-prep-session')
    expect(sid).toBeTruthy()

    // 取报告的 HTTP 断开：只改连接事实，不标失败、不重提交；后台照跑到终局
    await page.route('**/api/engine/preparation-sessions/**', (route) => route.abort())
    await expect(card(page)).toHaveAttribute('data-prep-connection', 'lost', { timeout: 30_000 })
    await expect(card(page)).toHaveAttribute('data-prep-state', 'offline')
    rmSync(hold)
    await expect
      .poll(async () => (await (await page.request.get(`${a.baseURL}/api/engine/preparation-sessions/${sid}`)).json()).phase, {
        timeout: 60_000,
      })
      .toBe('completed')
    expect(await card(page).getAttribute('data-prep-state')).toBe('offline') // 失联期间界面没有把它说成失败
    await page.unroute('**/api/engine/preparation-sessions/**')
    await expect(card(page)).toHaveAttribute('data-prep-connection', 'ok', { timeout: 30_000 })
    await expect(card(page)).toHaveAttribute('data-prep-state', 'completed')
    expect(starts(log)).toBe(1) // 失联 / 重连没有重提交任何执行

    // 应用重启：同一端口、**同一份数据 / 配置目录**起一个新后端（同一台机器上的重启：内存里的会话都没了，本机的
    // 数据目录还在）→ 旧会话 404 → 只重建检查，不重跑。fixtures 的 stop 会删整个临时根，先把两个目录存下来。
    // （以前这里每次重启都换一个全新的数据目录——那等于「换了一台机器」：T12 起 input 回答的上下文摘要只在本机数据
    // 目录的侧表里，换机器只当建议重新问，这是有意的安全方向，而不是「重启丢了上下文」）
    const port = a.port
    const keptData = path.join(root, 'kept-data')
    const keptConfig = path.join(root, 'kept-config')
    cpSync(a.dataDir, keptData, { recursive: true })
    const srcConfig = path.join(path.dirname(a.dataDir), 'config')
    if (existsSync(srcConfig)) cpSync(srcConfig, keptConfig, { recursive: true })
    else mkdirSync(keptConfig, { recursive: true })
    // 后端进程重启，客户端保持打开。受控 shutdown 会先清项目再等 worker 退出；此时的 no_project
    // 会让旧页退回项目选择，测不到「旧会话 404 → 重建检查」。新服务就绪后再重连。
    await page.context().setOffline(true)
    await a.stop()
    second = await startApp({
      figures: project,
      port,
      env: { TAVOTTO_DATA_DIR: keptData, TAVOTTO_CONFIG_DIR: keptConfig },
    })
    const missingSession = page.waitForResponse(
      (response) =>
        response.request().method() === 'GET' &&
        new URL(response.url()).pathname === `/api/engine/preparation-sessions/${sid}`,
      { timeout: 60_000 },
    )
    await page.context().setOffline(false)
    const missing = await missingSession
    expect(missing.status()).toBe(404)
    expect(await missing.json()).toMatchObject({ code: 'preparation_session_not_found' })
    await expect(card(page)).toHaveAttribute('data-prep-state', 'restarted', { timeout: 60_000 })
    // 重建的只读检查：报告里有后端的 run_when_ready，主按钮是「打开并运行」（不自动认领）
    await expect(card(page).locator('[data-prep-primary]')).toHaveAttribute('data-prep-primary', 'run_when_ready')
    await page.waitForTimeout(2000)
    expect(starts(log)).toBe(1)

    // 明确停止：本会话新建的会话在停住时当场关掉（不等脚本自己跑完）
    writeFileSync(hold, 'hold')
    await primary(page).click()
    // 同一台机器重启：记住的回答连同本机侧表里的上下文都还在，按上下文原样复用（ADR 0099 §九 / §十）——不再问。
    // （以前这里写成「复用或再问一次都行」，再按某一刻读到的 running|input 分支：input 晚于 running 到来时就走错分支，
    // 停在问题上去点「停止」——这条用例在 T12 之后的「本机稳定红」就是这个竞态 + 每次重启换数据目录）
    const state = card(page)
    // 判据是脚本自己写的 gate 行（input 答完之后才写）：starts==2 只说明脚本开跑，不说明已停在闸门上；
    // 若回答没被复用、问题晚到，就在这里答一次（只答一次），避免停在没有「停止」之外主按钮的 input 态
    let answered = false
    await expect
      .poll(
        async () => {
          if (runs(log).filter((r) => r.event === 'gate').length >= 2) return true
          if ((await state.getAttribute('data-prep-state')) === 'input' && !answered) {
            const form = card(page).locator('[data-prep-input]')
            if (await form.count()) {
              answered = true
              await form.locator('[data-script-input-answer]').fill('1')
              await form.locator('[data-script-input-submit]').click()
            }
          }
          return false
        },
        { timeout: 120_000 },
      )
      .toBe(true)
    expect(starts(log)).toBe(2) // 脚本真的开跑了（停在闸门上）
    await expect(state).toHaveAttribute('data-prep-state', 'running', { timeout: 60_000 })
    await page.waitForTimeout(1500) // 若回答没被复用，问题会在脚本开跑后立刻到来：给它时间出现，再断言它没有
    await expect(state).toHaveAttribute('data-prep-state', 'running')
    await expect(page.locator('[data-script-input-answer]')).toHaveCount(0)
    await card(page).locator('[data-prep-stop]').click() // 停止（文字按钮；主按钮是「放到后台」）
    await expect(state).toHaveAttribute('data-prep-state', 'cancelled', { timeout: 30_000 })
    expect(existsSync(hold)).toBe(true) // 闸门还在：是取消当场关掉了会话，不是脚本自己跑完
    expect(runs(log).filter((r) => r.event === 'done').length).toBe(1)
  } finally {
    if (existsSync(hold)) rmSync(hold)
    // 先放掉闸门并等应用真正退出，再删目录：Windows 上 worker 还握着 sandbox 目录时 rmSync 会 EBUSY，
    // 且清理报错不许盖住主失败
    await second?.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})

/**
 * 脚本出错卡（UX 3.1）：故意出错的脚本（第 6 行引用了没有定义的名称）。未连接 AI（e2e 里没有任何 AI）→ remedy 是 connect_ai：
 * 标题「{{script}} 未能生成」、原因句、主按钮「复制修复说明」；卡片正文没有英文 traceback，完整错误在「技术详情」里；
 * 点复制后剪贴板里有脚本名、错误、行号与出错代码（真剪贴板，`clipboard-read`），主按钮换成「重新运行」。
 */
test('脚本出错卡：标题、原因句、复制修复说明（剪贴板内容）、技术详情里才有 traceback', async ({ app, page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-prep-err-'))
  const project = path.join(root, 'proj')
  mkdirSync(project, { recursive: true })
  writeFileSync(
    path.join(project, 'fig8_broken.py'),
    [
      'import matplotlib',
      'matplotlib.use("Agg")',
      'import matplotlib.pyplot as plt',
      '',
      'fig, ax = plt.subplots()',
      'ax.plot(x, y)',
      'fig.savefig("fig8.pdf")',
      '',
    ].join('\n'),
    'utf-8',
  )
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)
    // 单脚本：欢迎状态的主按钮是「打开」（= 打开并运行，认领一次）；点它之后准备卡自动出现在对应状态
    await expect(page.locator('[data-welcome-primary="open"]')).toBeVisible({ timeout: 30_000 })
    await expect(card(page)).toHaveCount(0)
    await page.locator('[data-welcome-primary="open"]').click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'failed', { timeout: 60_000 })
    await expect(card(page).locator('[data-prep-line]')).toHaveText('fig8_broken 未能生成')
    await expect(card(page).locator('[data-prep-script-error-reason]')).toHaveText('脚本第 6 行引用了尚未定义的名称。')
    await expect(primary(page)).toHaveAttribute('data-prep-primary', 'copy_fix')
    await expect(primary(page)).toHaveText('复制修复说明')
    // 卡片正文没有英文 traceback、没有红色错误块；展开「技术详情」才有
    await expect(card(page).locator('[data-prep-error]')).toHaveCount(0)
    await expect(card(page)).not.toContainText('NameError')
    const details = await openDetails(page)
    await expect(details.locator('[data-prep-error]')).toContainText("NameError: name 'x' is not defined")
    // 详情只留一行异常 + 一行位置：不再放出错代码片段与整段 traceback（维护者定），完整原文收在「技术信息」折叠里
    await expect(details).toContainText('第 6 行')
    await expect(details.locator('[data-prep-excerpt]')).toHaveCount(0)
    const full = details.locator('[data-prep-traceback] pre')
    await expect(full).toBeHidden() // 折叠默认关
    await details.locator('[data-prep-traceback] > summary').click()
    await expect(full).toBeVisible()
    await expect(full).toContainText('Traceback (most recent call last)')

    await primary(page).click() // 复制修复说明
    await expect(card(page).locator('[data-prep-fix-copied]')).toBeVisible()
    await expect(primary(page)).toHaveText('重新运行')
    const clip = await page.evaluate(() => navigator.clipboard.readText())
    expect(clip).toContain('脚本：fig8_broken.py')
    expect(clip).toContain("NameError: name 'x' is not defined")
    expect(clip).toContain('位置：第 6 行')
    expect(clip).toContain('6 | ax.plot(x, y)')
    expect(clip).toContain('完整错误信息：')
  } finally {
    await a?.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})
