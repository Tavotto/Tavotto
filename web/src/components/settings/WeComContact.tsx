import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { currentLocale, t as translate } from '@/i18n'
import qrUrl from '@/assets/wecom-contact-qr.png'
import { WECOM_CONTACT_URL } from '@/lib/contact'
import { DiagnosticDisclosure } from './SettingRow'

const wc = (key: string) => translate(`settings.diagnostics.send.contact.${key}`, { ns: 'dialogs' })

/**
 * 联系入口只在中文界面出现：判据是界面语言（`currentLocale()`），不看系统区域。
 * **刻意只认 zh-CN**：企业微信面向中国大陆用户；繁体、日韩与欧洲各语（二档）界面不出现这个入口。
 */
export function useWeComContactVisible(): boolean {
  useTranslation('dialogs')
  return currentLocale() === 'zh-CN'
}

/** 「加企业微信联系我们」文字链（系统浏览器打开，与其余外链同一写法）。 */
export function WeComLink() {
  return (
    <a
      href={WECOM_CONTACT_URL}
      target="_blank"
      rel="noreferrer"
      data-wecom-link
      className="underline underline-offset-2 hover:text-ink"
    >
      {wc('link')}
    </a>
  )
}

/**
 * 「联系维护者  企业微信 ›」一行：点开才展示文字链与二维码（img 展开才挂）。
 * 行尾的「企业微信」是渠道名，收起时就看得见；坐在帮助与诊断页的同一组里，与「开发者选项」同一种折叠行。
 */
export function WeComContactRow() {
  const [open, setOpen] = useState(false)
  return (
    <DiagnosticDisclosure
      variant="row"
      title={wc('row')}
      value={wc('channel')}
      onOpenChange={setOpen}
      data-diagnostics-contact
      data-settings-anchor="diagnostics.contact"
    >
      <span className="text-sm">
        <WeComLink />
      </span>
      {open && <WeComQrImage />}
    </DiagnosticDisclosure>
  )
}

/** 二维码图（展开后才挂）。 */
export function WeComQrImage() {
  return (
    // 原图（sha256 钉死、不改）上下各自带一条 2 px 的细边线；用外层裁掉 1 个显示像素（约 3.7 个原图像素，
    // 只吃线与线内侧的留白），二维码本体与左右留白原样保留
    <div className="mt-1 h-[158px] w-[160px] overflow-hidden rounded-md bg-paper" data-wecom-qr-crop>
      <img src={qrUrl} alt={wc('qrAlt')} width={160} height={160} data-wecom-qr-img className="-mt-px block max-w-none" />
    </div>
  )
}

/**
 * 发送确认框完成态、没有回信通道时，副标题位置的后半句：「想直接沟通？加企业微信联系我们」（仅中文界面，英文不渲染）。
 * 只是文字链（系统浏览器打开）；占位问题不存在——它替换副标题那一行，不新增行（#797 的发送按钮不跳位）。
 */
export function WeComDirectLine() {
  const visible = useWeComContactVisible()
  if (!visible) return null
  return (
    <>
      {' · '}
      {wc('hintNoId')}
      <WeComLink />
    </>
  )
}
