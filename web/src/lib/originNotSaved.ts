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
  kind: 'data' | 'style'
  wanted: unknown
  actual: unknown
  reason: string
}

/** 一句话里最多点名几项，其余只说总数（全部名字在「详情」里逐行给） */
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
) {
  const name = (entry: OriginNotSaved) => {
    let item: string
    if (entry.kind === 'data') {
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
  const said = entries.filter(e => e.reason !== 'follows')
  const names = (kind: OriginNotSaved['kind']) => [...new Set(said.filter(e => e.kind === kind).map(name))]
  const data = names('data')
  const style = names('style')
  const sentence = (items: string[], opens: boolean) => {
    const shown = items
      .slice(0, NAMED)
      .map((item, i) => (opens && i === 0 ? item : midSentence(item)))
      .join(t('topbar.originListJoin', { ns: 'workspace' }))
    return items.length > NAMED
      ? t('topbar.originAndMore', { ns: 'workspace', items: spaceAfter(shown), total: items.length })
      : shown
  }
  const all = [...data, ...style]
  // 超过一句话点得下的数目时，整张清单交给通知里的「详情」
  const list = data.length > NAMED || style.length > NAMED || all.length > NAMED ? all : undefined
  // 一项都没写进时不能说「可能无法完美显示」：它们根本不在副本里
  const message = nothingWritten
    ? msg('topbar.originNotSavedNone', { items: sentence(all, false) }, 'workspace')
    : data.length && style.length
      ? msg('topbar.originNotSavedBoth', { data: sentence(data, false), items: spaceAfter(sentence(style, false)) }, 'workspace')
      : data.length
        ? msg('topbar.originNotSavedData', { data: spaceAfter(sentence(data, false)) }, 'workspace')
        : msg('topbar.originNotSavedStyle', { items: spaceAfter(sentence(style, true)) }, 'workspace')
  return { message, list }
}
