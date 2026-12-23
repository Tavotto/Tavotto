import { ChevronRight, Link2 } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { t as translate } from '@/i18n'
import type { Manifest, ManifestElement } from '@/lib/api'
import { colorbarCovers } from '@/lib/colormapAlias'
import { useUiStore } from '@/store/uiStore'
import { Button } from '../ui/Button'
import { Details, Summary } from '../ui/Details'
import { Tip } from '../ui/Tooltip'
import { engineLabel } from './roles/registry'

/**
 * 色条与它上色的图像 / 集合**共用一份色阶**（审计 T22 / T23）：色图、上下限
 * 在两边都能改，改哪边另一边都跟着变（引擎 `ALIAS_GROUPS`，同一份状态的两个
 * gid）。这一行把关系说出口，并给一个「选中对方」的入口——两边各显示一次
 * 色阶字段本身没有错，错的是不说它们是同一份。
 *
 * 判据只认 manifest 的 `mappable_gid` / `scale_gids`（引擎反查 `cb.mappable`
 * 与共用 norm 对象的兄弟得来），不猜「两边 cmap 名字相同就是一对」。原理挂在按钮的悬停提示上（键盘也到得了），
 * 不是一段常驻说明。
 */
const el = (key: string, values?: Record<string, unknown>) =>
  translate(`element.${key}`, { ns: 'inspector', ...(values ?? {}) })

/** 色阶的另一端：色条 → 它的 mappable；图像 / 集合 → 给它上色的色条 */
export function colorScalePartner(
  manifest: Manifest,
  element: ManifestElement,
): ManifestElement | null {
  if (element.role === 'colorbar') {
    return element.mappable_gid
      ? (manifest.elements.find((e) => e.gid === element.mappable_gid) ?? null)
      : null
  }
  // 给它上色的色条：直接挂着的，或经共用 norm 一起上色的（`scale_gids`）。**只指向
  // 还摆着色阶控件的色条**（它的 cmap 字段在）：色条自己的 mappable 映射断了时引擎把
  // 控件收起来，这里不摆一个指向空处的入口；覆盖关系本身（回到脚本原样要清谁）
  // 走 `colormapAliasGids`，与这条链接分开判。
  // 两块共用 norm 的网格各挂一条色条时，A 的 `scale_gids` 也盖着 mesh_b——B 的页面要
  // 指向**直接挂着它的** B（名称 / 方向 / 落位各是各的），不是先出现在清单里的 A
  const withControls = (e: ManifestElement) =>
    e.role === 'colorbar' && e.editable.some((f) => f.prop === 'cmap')
  return (
    manifest.elements.find((e) => withControls(e) && e.mappable_gid === element.gid) ??
    manifest.elements.find((e) => withControls(e) && colorbarCovers(e, element.gid)) ??
    null
  )
}

export function ColorScaleLink({
  manifest,
  element,
}: {
  manifest: Manifest
  element: ManifestElement
}) {
  const partner = colorScalePartner(manifest, element)
  const unowned = element.role === 'colorbar' && element.owner_status === 'undeclared'
  if (!partner && !unowned) return null
  const label = partner ? engineLabel(partner.label) : ''
  return (
    <>
      {partner && (
        <div
          data-color-scale-link={partner.gid}
          className="mb-2 flex min-w-0 items-center gap-1.5 rounded-md bg-surface-hover px-2.5 py-1.5"
        >
          <Link2 size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
          <span className="min-w-0 flex-1 truncate text-xs text-ink-2" title={el('colorScaleTip')}>
            {/* 名字以编号结尾时（「线集合 1」）与后面的汉字隔开；多余的空格由浏览器折叠 */}
            {el('colorScaleLinked', { label: /[0-9A-Za-z]$/.test(label) ? `${label} ` : label })}
          </span>
          <Tip label={el('colorScaleTip')}>
            <Button
              size="sm"
              className="shrink-0 text-ink-2"
              onClick={() => useUiStore.getState().setSelectedGid(partner.gid)}
              aria-label={el('selectScalePartner', { label })}
            >
              {el('selectScalePartnerShort')}
              <ChevronRight size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
            </Button>
          </Tip>
        </div>
      )}
      {unowned && (
        <Details
          data-colorbar-ownership
          className="mb-2 rounded-md bg-surface-hover px-2.5 py-1.5 text-xs text-ink-2"
        >
          <Summary>{el('colorbarOwnershipUnknown')}</Summary>
          <p className="mt-2">{el('colorbarOwnershipHelp')}</p>
          <code className="mt-1 block break-all">fig.colorbar(mappable, cax=cax, ax=ax)</code>
          <p className="mt-2">{el('colorbarOwnershipShared')}</p>
          <code className="mt-1 block break-all">fig.colorbar(mappable, cax=cax, ax=[b, c])</code>
        </Details>
      )}
    </>
  )
}
