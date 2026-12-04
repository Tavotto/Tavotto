import { chmodSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

/**
 * 假 `codex` CLI 所在目录（放进 PATH 前面）：让改图助手 / 审阅交给 Agent 认为有一个「可用」的连接（订阅登录 sub:codex）。
 * 它从不被真调来改图——修改方案的模型缝由 `tests/support/e2e_change_plan_app.py` 换成假件。POSIX 写 shell 脚本、Windows 写 `.cmd`。
 */
export function fakeCodexDir(): string {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'tavotto-fake-codex-'))
  mkdirSync(dir, { recursive: true })
  if (process.platform === 'win32') {
    writeFileSync(path.join(dir, 'codex.cmd'), '@echo off\r\nif "%1"=="--version" echo codex-cli 0.0.1\r\nif "%1"=="login" echo Logged in\r\n')
  } else {
    const bin = path.join(dir, 'codex')
    writeFileSync(bin, `#!/bin/sh\ncase "$1" in\n  --version) echo "codex-cli 0.0.1" ;;\n  login) echo "Logged in" ;;\n  *) sleep 1 ;;\nesac\n`)
    chmodSync(bin, 0o755)
  }
  return dir
}
