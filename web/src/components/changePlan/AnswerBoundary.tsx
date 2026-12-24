import { Component, type ErrorInfo, type ReactNode } from 'react'
import { reportUnexpectedError } from '@/lib/unexpectedErrors'

/**
 * 一张回答卡的错误边界（ADR 0245 第三节「坏了就退回文字」）：卡片画的时候抛错，只有这张卡换成 `fallback`（等价的 Markdown），
 * 不让错误冒到整个应用的 `ErrorBoundary`（那会把编辑器换成崩溃页）。错误照样记进诊断，不弹提示：回答的字都还在。
 * `resetKey` 变了（换了一份回答、图改过后数据重算）就再画一次卡片。
 */
export class AnswerBoundary extends Component<{ resetKey: string; fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // console 是开发 / 诊断通道，不翻译
    console.error('回答卡片出错，改为显示文字:', error)
    reportUnexpectedError({ source: 'boundary', error, componentStack: info.componentStack ?? undefined })
  }

  componentDidUpdate(prev: { resetKey: string }) {
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false })
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}
