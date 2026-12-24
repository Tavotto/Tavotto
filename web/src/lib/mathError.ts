/**
 * matplotlib 公式解析失败的原文是 pyparsing 的英文长句（`ParseFatalException: Unknown symbol: \foo, found …`）。
 * 认得出是哪个命令写错时取出它，界面点名那一个就够；其余错误返回 undefined，由调用方照旧显示原文。
 */
export function unknownMathSymbol(text: string | undefined): string | undefined {
  return /Parse\w*Exception: Unknown symbol: (\\\w+)/.exec(text ?? '')?.[1]
}
