/**
 * 「工程副本里哪几项没有照预览写进去」在界面上怎么说。后端只给内部标识（gid / prop），
 * 这里换成元素树和属性栏的同一套叫法；标识本身不进界面。
 */
import { engineLabel, propLabel } from '@/components/inspector/roles/registry'
import { i18n, msg, t } from '@/i18n'
import type { Manifest } from '@/lib/api'

export type OriginNotSaved = {
  page: string | null
  gid: string | null
  prop: string
  /** `setting`：图表自身的设置（不是某个图元的属性），`prop` 是它在图表模型里的键 */
  kind: 'data' | 'style' | 'setting'
  wanted: unknown
  actual: unknown
  reason: string
}

/** 「连接数据」里叫得出名字的图表设置；其余按「页面外观」说 */
const SETTING_NAMES = {
  radius: 'chartBind.sectorRadius',
  hole_fraction: 'chartBind.ringHole',
  ring_gap: 'chartBind.ringGap',
  sweep_angle: 'chartBind.sectorSweep',
  min_label_percent: 'chartBind.minSectorLabelPercent',
  colors: 'chartBind.rootPalette',
} as const

/** 一句话里最多点名几项；超过就只说总数，名字在「详情」里逐行给 */
const NAMED = 3

/** 中文里夹着字母数字时与汉字之间留一个空格；引号等全角标点旁不留 */
const chinese = () => i18n.language === 'zh-CN'
const spaceAfter = (s: string) => (chinese() && /[A-Za-z0-9)%]$/.test(s) ? `${s} ` : s)
const spaceBefore = (s: string) => (chinese() && /^[A-Za-z0-9(]/.test(s) ? ` ${s}` : s)
/** 英文句中的名字不大写；「X axis」、缩写这类原样 */
const midSentence = (s: string) => (!chinese() && /^[A-Z][a-z]/.test(s) ? s[0].toLowerCase() + s.slice(1) : s)

export function originNotSavedMessage(
  entries: OriginNotSaved[],
  manifestOf: (page: string | null) => Manifest | undefined,
  pageCount: number,
  nothingWritten = false,
  /** 整页一项都没写进的图页：主句已另说，这里的句子不再提它们，具体项目只进清单 */
  unwrittenPages: string[] = [],
) {
  const name = (entry: OriginNotSaved) => {
    let item: string
    if (entry.kind === 'setting') {
      const known = SETTING_NAMES[entry.prop as keyof typeof SETTING_NAMES]
      item = known ? t(known, { ns: 'workspace' }) : t('topbar.originPageAppearance', { ns: 'workspace' })
    } else if (entry.kind === 'data') {
      // `Book2_D[0:8]` 是同一列的行段：界面只说列名
      const column = entry.gid?.replace(/\[.*\]$/, '')
      item = column ? t('topbar.originDataColumn', { ns: 'workspace', column }) : t('topbar.originWorksheet', { ns: 'workspace' })
    } else {
      const element = manifestOf(entry.page)?.elements.find(el => el.gid === entry.gid)
      const object = element ? engineLabel(element.label) : t('topbar.originPageAppearance', { ns: 'workspace' })
      item = !element || entry.prop === 'geometry' || entry.prop === 'object'
        ? object
        : t('topbar.originObjectProp', {
            ns: 'workspace',
            object: spaceAfter(midSentence(object)),
            prop: spaceBefore(propLabel(entry.prop, element.role)),
          })
    }
    return pageCount > 1 && entry.page
      ? t('topbar.originPageItem', { ns: 'workspace', page: entry.page, item: spaceBefore(item) })
      : item
  }
  // 一项没写进去，图上别的值（刻度、位置、内部绑定）往往跟着不同：只点用户改过的项。
  // 后端保证至少有一项不是跟着变的。
  // 例外：一页只改了界面上叫不出名字的设置，而图上看得出差别时，改为点出跟着变的那些对象，比「页面外观」具体。
  const nameless = (e: OriginNotSaved) => e.kind === 'setting' && !(e.prop in SETTING_NAMES)
  const shows = (e: OriginNotSaved) => e.reason === 'follows' && e.kind === 'style'
    && !!manifestOf(e.page)?.elements.some(el => el.gid === e.gid)
  const byLook = new Set(entries.map(e => e.page).filter(page => {
    const own = entries.filter(e => e.page === page)
    return own.some(shows) && own.every(e => e.reason === 'follows' || nameless(e))
  }))
  const said = entries.filter(e => (byLook.has(e.page) ? shows(e) : e.reason !== 'follows'))
  const whole = (e: OriginNotSaved) => !nothingWritten && e.page !== null && unwrittenPages.includes(e.page)
  const names = (data: boolean) => [...new Set(said.filter(e => (e.kind === 'data') === data && !whole(e)).map(name))]
  const lost = [...new Set(said.filter(whole).map(name))]
  const data = names(true)
  const style = names(false)
  const all = [...data, ...style]
  const join = (items: string[], opens: boolean) =>
    items.map((item, i) => (opens && i === 0 ? item : midSentence(item))).join(t('topbar.originListJoin', { ns: 'workspace' }))
  const manyData = data.length > NAMED
  const manyStyle = style.length > NAMED
  // 数据列与样式同时出现时数据照样点名；只有自己超过上限才数个数
  const dataSaid = manyData ? t('topbar.originDataColumns', { ns: 'workspace', total: data.length }) : join(data, false)
  const counted = (nothingWritten ? all.length > NAMED : manyData || manyStyle) ? all.length : undefined
  const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
  // 清单：数据项排最前并标明没有写入
  const list = counted || lost.length
    ? [...[...lost, ...data].map(item => upper(t('topbar.originListDataRow', { ns: 'workspace', item }))), ...style.map(upper)]
    : undefined
  // 一项都没写进时不能说「可能无法准确显示」：它们根本不在副本里。超过上限的总数由主句说
  if (nothingWritten) {
    const message = counted ? undefined : msg('topbar.originNotSavedNone', { items: join(all, false) }, 'workspace')
    return { message, list, total: counted }
  }
  if (!all.length) return { message: undefined, list, total: undefined }
  const message = data.length && style.length
    ? manyStyle
      ? msg('topbar.originNotSavedBothCount', { data: spaceAfter(dataSaid), total: style.length }, 'workspace')
      : msg('topbar.originNotSavedBoth', { data: spaceAfter(dataSaid), items: spaceAfter(join(style, false)) }, 'workspace')
    : data.length
      ? msg('topbar.originNotSavedData', { data: spaceAfter(dataSaid) }, 'workspace')
      : manyStyle
        ? msg('topbar.originNotSavedStyleCount', { total: style.length }, 'workspace')
        : msg('topbar.originNotSavedStyle', { items: spaceAfter(join(style, true)) }, 'workspace')
  return { message, list, total: counted }
}
