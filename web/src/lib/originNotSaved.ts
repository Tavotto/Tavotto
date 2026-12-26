/**
 * 「工程副本里哪几项没有照预览写进去」在界面上怎么说。后端只给内部标识（gid / prop），
 * 这里换成元素树和属性栏的同一套叫法；标识本身不进界面。
 */
import { engineLabel, propLabel } from '@/components/inspector/roles/registry'
import { msg, t } from '@/i18n'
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

/** 一句话里最多点名几项，其余只说总数 */
const NAMED = 3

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
        : t('topbar.originObjectProp', { ns: 'workspace', object, prop: propLabel(entry.prop, element.role) })
    }
    return pageCount > 1 && entry.page ? t('topbar.originPageItem', { ns: 'workspace', page: entry.page, item }) : item
  }
  // 一项没写进去，图上别的值（刻度、位置、内部绑定）往往跟着不同：只点用户改过的项。
  // 后端保证至少有一项不是跟着变的。
  const said = entries.filter(e => e.reason !== 'follows')
  const list = (kind: OriginNotSaved['kind']) => {
    const names = [...new Set(said.filter(e => e.kind === kind).map(name))]
    const shown = names.slice(0, NAMED).join(t('topbar.originListJoin', { ns: 'workspace' }))
    return names.length > NAMED ? t('topbar.originAndMore', { ns: 'workspace', items: shown, total: names.length }) : shown
  }
  const data = list('data')
  const style = list('style')
  // 一项都没写进时不能说「可能无法完美显示」：它们根本不在副本里
  if (nothingWritten) {
    const items = [data, style].filter(Boolean).join(t('topbar.originListJoin', { ns: 'workspace' }))
    return msg('topbar.originNotSavedNone', { items }, 'workspace')
  }
  if (data && style) return msg('topbar.originNotSavedBoth', { data, items: style }, 'workspace')
  return data
    ? msg('topbar.originNotSavedData', { data }, 'workspace')
    : msg('topbar.originNotSavedStyle', { items: style }, 'workspace')
}
