// 新手引导舞台（ADR 0229）「出图之后」各站的抓取：在隔离开发实例上真点一遍，每个时刻存全部 store 快照与同尺寸截图。
//
// 数据路（每种画法 × 每种纵轴标题写法各跑一遍，各用一个新项目目录 STAGE_SRC_ROOT/<画法>-<写法>/kinetics）：
//   C  「创建可编辑图」之后（左边抽屉在真界面上收起）           只在写法 0 那一遍存
//   D  在元素树里点中纵轴标题（点完收起抽屉；不抢焦点、无浮条）    只在写法 0 那一遍存
//   E  纵轴标题改成这种写法、失焦提交
//   G  精修做完、导出之前（E 之后什么都不做直接抓；导出站第一拍「指向顶栏导出按钮」用）
//   I  导出对话框（顶栏「导出」打开）
//   J  在导出对话框里真点「导出」之后（写进隔离项目自己的 export 目录）
// 脚本路（STAGE_PATH=script，项目里放随包的 fig1_kinetics.py / paper_style.py / kinetics.csv）：
//   S0 打开项目（右下角真准备卡「发现绘图脚本」）  S1 点「打开并运行」、跑完出图  S2 点中图例（真检查报「图例压住数据」）
//   S3 图例换到这种位置（右下 / 下中，都不压曲线）  之后 G / I / J 同上
//
// 用法（在 web/ 下）：STAGE_URL=<隔离开发实例地址> STAGE_SRC_ROOT=<目录> node scripts/onboarding-stage-capture-story.cjs <outdir> <画法|script> <写法 0|1|2> [light|dark]
//   写法 2 = 精修站「跳过这一步」：不改图，E / S3 与 G 都是改之前那一刻，之后照常 I / J（导出站如实是没改的图）
// （STAGE_SRC_ROOT 放在后端实例的隔离目录 STAGE_DATA_ROOT 下的 stage-src/ 里：生成脚本按它脱敏路径）
// 不发模型请求：抓之前把隔离后端的「读懂数据」关掉、结束放回；页面看到的 AI 连接一律为空。
const { chromium } = require('@playwright/test');
const fs = require('fs');
const path = require('path');
const { APP_READY, welcomeSeen, snap, routeNewUser, understandingOff, openProject, trackInflight } = require('./onboarding-stage-lib.cjs');

const out = process.argv[2];
const code = process.argv[3];
const label = Number(process.argv[4] ?? 0);
const theme = process.argv[5] || 'light';
const BASE = process.env.STAGE_URL;
if (!BASE) throw new Error('STAGE_URL 未设置：指向隔离开发实例（数据目录 / 配置目录在 STAGE_DATA_ROOT 下）');
const ROOT = process.env.STAGE_SRC_ROOT;
const REPO = path.join(__dirname, '..', '..');
/** 抓取用的示例文件取自随包的舞台模板（脚本路那份含 kinetics.csv / fig1_kinetics.py / paper_style.py），与舞台运行时同一份 */
const TUTORIAL = path.join(REPO, 'src/tavotto/resources/onboarding_stage/script');
const TITLES = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'src/i18n/locales/zh-CN/ai.json'), 'utf8')).dataFigureV2.candidate;
/** 精修的两种写法：数据路是纵轴标题（与 candidates.ts 的 STAGE_YLABELS 同序）；脚本路是图例位置（与 STAGE_LEGEND_SPOTS 同序） */
const LABELS = ['Conversion (–)', 'Conversion α (–)'];
const LEGEND_SPOTS = ['右下', '下中'];
const script = code === 'script';

(async () => {
  if (!ROOT || !(script || TITLES[code]) || ![0, 1, 2].includes(label)) throw new Error('用法见文件头');
  const dir = path.join(ROOT, `${code}-${label}`, 'kinetics');
  if (fs.existsSync(dir)) throw new Error('项目目录已存在，换一个 STAGE_SRC_ROOT：' + dir);
  fs.mkdirSync(dir, { recursive: true });
  for (const f of script ? ['kinetics.csv', 'fig1_kinetics.py', 'paper_style.py'] : ['kinetics.csv']) fs.copyFileSync(path.join(TUTORIAL, f), path.join(dir, f));
  fs.mkdirSync(out, { recursive: true });
  const b = await chromium.launch();
  const c = await b.newContext({ viewport: { width: 1280, height: 860 }, locale: 'zh-CN', colorScheme: theme });
  const p = await c.newPage();
  await p.addInitScript(() => performance.setResourceTimingBufferSize(100000));
  await welcomeSeen(p);
  await routeNewUser(p);
  const settle = trackInflight(p);
  const restore = await understandingOff(c, BASE);
  const tag = `${code}-${label}`;
  const saved = {};
  // 画布底部浮着的一次性提示（「左侧「问题」可定位对象…」「已在新画布…里打开」）：在真界面上点 × 关掉再抓——
  // 舞台镜头里左轨不出镜，前一句会让人去找一个看不见的东西
  const closeToasts = async () => {
    for (let i = 0; i < 6; i++) {
      // 只关这两条提示（按界面原文认），别的浮层（如右下角「发现绘图脚本」准备卡）不碰
      const btn = p.locator('[data-toast-layout][data-state="open"]').filter({ hasText: /左侧「问题」可定位|已在新画布/ }).locator('button[aria-label]:not([data-toast-action])').first();
      if (!(await btn.count())) break;
      await btn.click({ force: true }).catch(() => {});
      await p.waitForTimeout(450);
    }
  };
  const save = async (m) => {
    await closeToasts();
    await p.screenshot({ path: `${out}/real-${tag}-${m}-${theme}.png` });
    const s = await snap(p);
    fs.writeFileSync(`${out}/snap-${tag}-${m}-${theme}.json`, JSON.stringify(s));
    saved[m] = s.dropped.filter((d) => !d.endsWith('not loaded')).length;
  };
  const rail = (id) => p.locator(`[data-rail="${id}"]`).first();
  const openRail = () => p.locator('nav [data-rail][aria-expanded="true"]').first();
  const collapse = async () => {
    if (await openRail().count()) {
      await openRail().click();
      await settle();
    }
  };
  const blur = () => p.evaluate(() => (document.activeElement instanceof HTMLElement ? document.activeElement.blur() : undefined));
  try {
    await p.goto(BASE + '/');
    await p.waitForSelector(APP_READY, { timeout: 60000 });
    await settle();
    await openProject(p, dir);
    await settle(2000);
    // 顶栏的「新手教程」胶囊：在真界面上点掉（引导里不再套一个引导入口）
    const chipClose = p.locator('[data-tutorial-chip] button').last();
    if (await chipClose.count()) {
      await chipClose.click();
      await settle();
    }

    if (!script) {
      await rail('data').click();
      await settle();
      await p.getByText('kinetics.csv').first().click({ timeout: 8000 });
      await p.waitForFunction(() => document.querySelectorAll('[data-figure-thumb="ready"]').length >= 4, null, { timeout: 60000 });
      await p.locator('[data-candidate-switch] [role=radio]', { hasText: TITLES[code].title }).click();
      await p.waitForTimeout(400);
      await p.locator('[data-candidate-create]').click();
      await p.waitForSelector('[data-candidate-create]', { state: 'detached', timeout: 60000 });
      await settle(2500);
      const elementsRail = await openRail().getAttribute('data-rail');
      await collapse();
      if (label === 0) await save('C');
      // 写法 2 = 精修站跳过：图保持没改的样子，E（精修之后）与 G（导出之前）都是这一刻
      if (label === 2) {
        await save('E');
        await save('G');
      }
      // 在元素树里点中纵轴标题（焦点在树上，右栏不抢焦点），点完收起抽屉
      if (label !== 2) await editYlabel(elementsRail);
    } else {
      await scriptPath();
    }

    // 导出：顶栏「导出」→ 对话框（I）→ 真点「导出」（J，写进隔离项目自己的 export 目录）
    await p.locator('[data-topbar] button', { hasText: '导出' }).last().click();
    await settle(1500);
    await save('I');
    await p.locator('[role="dialog"] button', { hasText: '开始导出' }).last().click();
    await settle(3000);
    await save('J');
  } finally {
    await restore();
    console.log(tag, 'dropped (non-unloaded)', JSON.stringify(saved));
    await b.close();
  }

  async function editYlabel(elementsRail) {
      await rail(elementsRail).click();
      await settle();
      await p.locator('[data-left-drawer]').getByText('Y 轴', { exact: false }).first().click();
      await settle();
      await collapse();
      if (label === 0) await save('D');
      const box = p.locator('[data-inspector-panel] [contenteditable="true"]').first();
      await box.click();
      await p.keyboard.press('ControlOrMeta+a');
      await p.keyboard.insertText(LABELS[label]);
      await blur();
      await settle(2500);
      await save('E');
      // 精修做完、导出之前（导出站第一拍）：不再做任何事
      await save('G');
  }

  async function scriptPath() {
      // 脚本路：打开项目时右下角那张真准备卡「发现绘图脚本 fig1_kinetics.py」（S0）→ 点「打开并运行」、跑完出图（S1）
      if (label === 0) await save('S0');
      await p.getByRole('button', { name: '打开并运行' }).first().click();
      await p.waitForSelector('[data-canvas-stage] [data-object-id]', { timeout: 120000 });
      await settle(3000);
      // 「已在新画布「新排版」里打开 · 撤销」这条没有 ×、不会自己消失：单图画布里「退出图内编辑」、Esc 都不离开这张图，
      // 只有「撤销」（撤掉放进去的图）或换到别的画布才收起——两样都会改掉这份项目，所以照真界面原样保留
      await collapse();
      if (label === 0) await save('S1');
      // 写法 2 = 精修站跳过：图保持没改的样子
      if (label === 2) {
        await save('S3');
        await save('G');
        return;
      }
      // 点中图例（元素树里那一行），点完收起抽屉
      await rail('elements').click();
      await settle();
      await p.locator('[data-left-drawer]').getByText('图例', { exact: true }).first().click();
      await settle();
      await collapse();
      if (label === 0) await save('S2');
      // 图例位置：右栏「位置」那一组真按钮
      await p.locator(`[data-inspector-panel] button[aria-label="${LEGEND_SPOTS[label]}"]`).first().click();
      await settle(2500);
      await save('S3');
      await save('G');
  }
})().catch((e) => {
  console.log(String(e).slice(0, 600));
  process.exit(1);
});
