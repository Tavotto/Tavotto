// 新手引导舞台（ADR 0229）的抓取：在**隔离**开发实例（vite → 隔离后端）上打开一个只有 kinetics.csv 的项目，
// 抓三个时刻（打开后 / 点左轨「数据」/ 四张备选出来、数据抽屉收起）的全部 zustand store 状态、同尺寸截图、备选缩略图与几样 GET 响应；
// 开始前在真界面上点掉顶栏的「新手教程」胶囊。
// 之后用 scripts/gen_onboarding_stage_fixture.py 脱敏写进 web/src/onboardingStage/fixtures/。
// 用法（在 web/ 下）：STAGE_SRC=<只有 kinetics.csv 的目录> STAGE_URL=<隔离开发实例地址> node scripts/onboarding-stage-capture.cjs <outdir> <light|dark>
// 不发模型请求：抓之前把隔离后端的「读懂数据」设为关、结束后放回；页面看到的 AI 连接一律是空的（新用户）。
const { chromium } = require('@playwright/test');
const fs = require('fs');
const out = process.argv[2];
const theme = process.argv[3] || 'light';
const BASE = process.env.STAGE_URL;
if (!BASE) throw new Error('STAGE_URL 未设置：指向隔离开发实例（数据目录 / 配置目录在 STAGE_DATA_ROOT 下）');
const VW = 1280, VH = 860;
const { APP_READY, welcomeSeen, snap, routeNewUser, understandingOff, openProject } = require('./onboarding-stage-lib.cjs');

(async () => {
  const b = await chromium.launch();
  const c = await b.newContext({ viewport: { width: VW, height: VH }, locale: 'zh-CN', colorScheme: theme });
  const p = await c.newPage();
  // 开发服务器的模块很多：资源计时缓冲默认 250 条，装不下就找不到已加载的 store 模块地址
  await p.addInitScript(() => performance.setResourceTimingBufferSize(100000));
  const reqs = [];
  p.on('request', (r) => { if (r.url().includes('/api/')) reqs.push(r.method() + ' ' + r.url().replace(/^https?:\/\/[^/]+/, '')); });
  // 新用户：没有任何已连接的 AI（只改响应里的连接列表，不发任何模型请求）
  await welcomeSeen(p);
  await routeNewUser(p);
  const thumbs = {};
  p.on('response', async (r) => {
    const u = r.url();
    if (u.includes('/api/ai/data-figure/propose')) { try { const j = await r.json(); console.log('propose keys', Object.keys(j), 'understanding' in j ? JSON.stringify(j.understanding) : 'no-understanding'); } catch {} }
    if (u.includes('/api/ai/data-figure/thumbnail/')) { try { thumbs[new URL(u).pathname] = { type: r.headers()['content-type'], body: (await r.body()).toString('base64') }; } catch {} }
  });
  await p.goto(BASE + '/');
  await p.waitForSelector(APP_READY, { timeout: 20000 });
  await p.waitForTimeout(2000);
  const SRC = process.env.STAGE_SRC;
  if (!SRC) throw new Error('STAGE_SRC 未设');
  c.__restore = await understandingOff(c, BASE);
  await openProject(p, SRC);
  await p.waitForTimeout(5000);
  // 顶栏的「新手教程」胶囊：在真界面上点掉（引导里不再套一个引导入口）
  const chipClose = p.locator('[data-tutorial-chip] button').last();
  if (await chipClose.count()) { await chipClose.click(); await p.waitForTimeout(600); }
  await p.screenshot({ path: `${out}/real-0-${theme}.png` });
  const Z = await snap(p);
  fs.writeFileSync(`${out}/snap0-${theme}.json`, JSON.stringify(Z));
  await p.locator('[data-rail="data"]').first().click();
  await p.waitForTimeout(2500);
  await p.screenshot({ path: `${out}/real-A-${theme}.png` });
  const A = await snap(p);
  fs.writeFileSync(`${out}/snapA-${theme}.json`, JSON.stringify(A));
  await p.getByText('kinetics.csv').first().click({ timeout: 8000 });
  await p.waitForFunction(() => document.querySelectorAll('[data-figure-thumb="ready"]').length >= 4, null, { timeout: 60000 });
  await p.waitForTimeout(2500);
  // 出图这一刻把左边的数据抽屉收起（再点一下左轨「数据」，真界面的收起）：镜头的左边落在工作面板的边界上
  await p.locator('[data-rail="data"]').first().click();
  await p.waitForTimeout(1200);
  await p.screenshot({ path: `${out}/real-B-${theme}.png` });
  const B = await snap(p);
  fs.writeFileSync(`${out}/snapB-${theme}.json`, JSON.stringify(B));
  // 每张备选点一下：预览切换后的状态
  const ids = await p.locator('[data-candidate-switch] [role=radio]').evaluateAll((els) => els.map((e) => e.textContent));
  console.log('candidate ids', ids);
  fs.writeFileSync(`${out}/reqs-${theme}.txt`, reqs.join('\n'));
  fs.writeFileSync(`${out}/thumbs-${theme}.json`, JSON.stringify(thumbs));
  // 舞台里真组件挂载时会去取的几样（舞台里不发请求，由隔离层按路径回这里记下的真响应）
  const GETS = ['/api/runtime/assets', '/api/license/status', '/api/registry', '/api/script_input/answers', '/api/profiles/style', '/api/profiles/spec'];
  const responses = await p.evaluate(async (paths) => {
    const o = {};
    for (const u of paths) { const r = await fetch(u); o[u] = { status: r.status, body: await r.json().catch(() => null) }; }
    return o;
  }, GETS);
  fs.writeFileSync(`${out}/responses-${theme}.json`, JSON.stringify(responses));
  console.log('A dropped', A.dropped.length, 'B dropped', B.dropped.length);
  console.log(B.dropped.join('\n'));
  await c.__restore();
  await b.close();
})().catch((e) => { console.log(String(e).slice(0, 400)); process.exit(1); });
