// 新手引导舞台（ADR 0229）抓取脚本共用的几样：store 清单、快照、新用户的拦截、「读懂数据」开关。
const fs = require('fs');
const path = require('path');
const SRC_ROOT = path.join(__dirname, '..', 'src');
const STORE_FILES = (() => {
  const files = [];
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const f = path.join(d, e.name);
      if (e.isDirectory()) walk(f);
      else if (/\.tsx?$/.test(e.name) && !/\.test\.tsx?$/.test(e.name) && /export const use[A-Za-z]+ ?= ?create/.test(fs.readFileSync(f, 'utf8'))) files.push(path.relative(SRC_ROOT, f));
    }
  };
  for (const d of ['store', 'lib', 'components', 'hooks']) walk(path.join(SRC_ROOT, d));
  return files;
})();

async function snap(p) {
  return p.evaluate(async (files) => {
    const res = {};
    const dropped = [];
    for (const f of files) {
      let m;
      const hit = performance.getEntriesByType('resource').map((e) => e.name).filter((u) => new URL(u).pathname === '/src/' + f);
      if (!hit.length) { dropped.push(f + ': not loaded'); continue; }
      const url = hit[hit.length - 1];
      try { m = await import(url); } catch (e) { dropped.push(f + ': import ' + e.message); continue; }
      for (const [name, v] of Object.entries(m)) {
        if (typeof v !== 'function' || typeof v.getState !== 'function' || typeof v.setState !== 'function') continue;
        const st = v.getState();
        const seen = new WeakSet();
        const keyOut = {};
        for (const [k, val] of Object.entries(st)) {
          if (typeof val === 'function') continue;
          try {
            const s = JSON.stringify(val, function (kk, x) {
              if (x instanceof Map) return { __map: [...x.entries()] };
              if (x instanceof Set) return { __set: [...x.values()] };
              if (x === undefined) return { __undef: 1 };
              if (typeof x === 'function') return undefined;
              if (x && typeof x === 'object') {
                if (x instanceof Element || x instanceof Blob || x instanceof AbortController) throw new Error('nonplain');
                if (seen.has(x) && !(Array.isArray(x))) { /* shared refs fine */ }
              }
              return x;
            });
            keyOut[k] = s === undefined ? { __undef: 1 } : JSON.parse(s);
          } catch (e) { dropped.push(`${f}#${name}.${k}: ${e.message}`); }
        }
        res[`${f}#${name}`] = keyOut;
      }
    }
    return { res, dropped };
  }, STORE_FILES);
}


/** 新用户：页面看到的 AI 连接一律是空的（只改响应，不发模型请求） */
async function routeNewUser(p) {
  // 新用户：没有已连接的 AI，本机也没装 Codex / Claude Code（与生成夹具时的脱敏同一口径，抓到的界面与舞台放回的一致）
  await p.route('**/api/ai/capabilities**', async (r) => {
    const res = await r.fetch();
    const j = await res.json();
    j.connections = [];
    if (Array.isArray(j.agents)) j.agents = j.agents.map((a) => ({ ...a, installed: false, login_account: null }));
    await r.fulfill({ response: res, json: j });
  });
  await p.route('**/api/ai/data-files**', async (r) => { const res = await r.fetch(); const j = await res.json(); j.understanding_available = false; j.understanding = { state: 'none', mode: 'auto', connection: null, options: [] }; await r.fulfill({ response: res, json: j }); });
  await p.route('**/api/ai/data-understanding**', async (r) => { await r.fulfill({ json: { understanding: { state: 'none', mode: 'auto', connection: null, options: [] } } }); });
}

/** 「读懂数据」在隔离后端上先关掉（直接打后端，不经页面上的拦截）；返回放回原模式的函数 */
async function understandingOff(c, base) {
  const was = (await (await c.request.get(base + '/api/ai/data-understanding')).json()).understanding;
  const setMode = (body) => c.request.post(base + '/api/ai/data-understanding', { data: body });
  const off = await setMode({ mode: 'off' });
  if (!off.ok()) throw new Error('关不掉「读懂数据」，不抓（避免真模型请求）：' + off.status());
  return () => setMode(was.mode === 'connection' ? { mode: 'connection', connection: was.chosen } : { mode: was.mode });
}

/** 用页面里已加载的那份模块（开发服务器给模块地址带了时间戳，要按资源计时里的真地址取） */
async function openProject(p, dir) {
  await p.evaluate(async (d) => {
    const url = performance.getEntriesByType('resource').map((e) => e.name).filter((u) => new URL(u).pathname === '/src/store/projectStore.ts').pop();
    const m = await import(url);
    await m.useProjectStore.getState().open(d);
  }, dir);
}

/** 等后端请求都回来（SSE、长轮询不算；挂了 15 秒以上的也不再算——那是后台慢任务，不是这一步的画面），再多等一拍让画面落定 */
function trackInflight(p) {
  const live = new Map();
  const counts = (r) => r.url().includes('/api/') && !/\/api\/(events|script_input\/listen)/.test(r.url());
  p.on('request', (r) => { if (counts(r)) live.set(r, Date.now()); });
  p.on('requestfinished', (r) => live.delete(r));
  p.on('requestfailed', (r) => live.delete(r));
  const busy = () => [...live.values()].filter((t) => Date.now() - t < 15000).length;
  return async (settle = 1200, timeout = 45000) => {
    const t0 = Date.now();
    for (;;) {
      await p.waitForTimeout(250);
      if (busy() === 0) { await p.waitForTimeout(settle); if (busy() === 0) return; }
      if (Date.now() - t0 > timeout) { console.log('settle: 仍有请求在途，照常往下走'); return; }
    }
  };
}

module.exports = { STORE_FILES, snap, routeNewUser, understandingOff, openProject, trackInflight };
