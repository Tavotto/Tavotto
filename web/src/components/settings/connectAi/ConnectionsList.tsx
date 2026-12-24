import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { AiCapabilities } from '@/lib/api'
import { cn } from '@/lib/utils'
import { ChevronRight } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { FieldGroup, FormSection } from '../../ui/FormSection'
import { CompatibleEndpoint } from './CompatibleEndpoint'
import { ag, cx } from './copy'
import { ConnectionManage } from './ConnectionManage'
import { connectionOf, connectionsOf, customConnections, customVendorOf, isCnFirst, listedVendors, methodsOf } from './vendors'
import { VendorRow } from './VendorRow'

const HAIRLINE = 'relative before:absolute before:inset-x-4 before:top-0 before:h-px before:bg-border'

/**
 * 设置 → 改图助手 的主体：厂商同级列表，分「国内 / 海外」两组（中文界面国内在前），每行一个动作；
 * 底部「其他兼容接口…」。Codex / Claude Code 不再是入口——它们就是这里的「ChatGPT」「Claude」两行（订阅登录）。
 */
export function ConnectionsList({ caps }: { caps: AiCapabilities }) {
  useTranslation('dialogs')
  const [manual, setManual] = useState(false)
  const allVendors = listedVendors(caps)
  // 「Tavotto Agent」（内置 AI）是我们自己的，不属于国内 / 海外任何一组：单独放在最前，不带分组标题
  const hostedVendors = allVendors.filter((v) => v.connect === 'hosted')
  const vendors = allVendors.filter((v) => v.connect !== 'hosted')
  const groups = (isCnFirst() ? (['cn', 'global'] as const) : (['global', 'cn'] as const))
    .map((region) => ({ region, items: vendors.filter((v) => v.region === region) }))
    .filter((g) => g.items.length > 0)

  return (
    <div data-connect-list className="contents">
      {hostedVendors.length > 0 && (
        <FormSection data-connect-group="hosted">
          <FieldGroup>
            <ul className="flex flex-col p-0">
              {hostedVendors.map((v, i) => (
                <VendorRow
                  key={v.id}
                  vendor={v}
                  className={cn(i > 0 && HAIRLINE)}
                  connection={connectionOf(caps, v)}
                  connections={connectionsOf(caps, v)}
                  onConnected={() => undefined}
                />
              ))}
            </ul>
          </FieldGroup>
        </FormSection>
      )}
      {groups.map((g) => (
        <FormSection key={g.region} title={g.region === 'cn' ? cx('regionCn') : cx('regionGlobal')} data-connect-group={g.region}>
          <FieldGroup>
            <ul className="flex flex-col p-0">
              {g.items.map((v, i) => (
                <VendorRow
                  key={v.id}
                  vendor={v}
                  className={cn(i > 0 && HAIRLINE)}
                  connection={connectionOf(caps, v)}
                  connections={connectionsOf(caps, v)}
                  onConnected={() => undefined}
                  manage={(c) => <ConnectionManage vendor={v} connection={c} />}
                />
              ))}
            </ul>
          </FieldGroup>
        </FormSection>
      ))}
      {customConnections(caps).length > 0 && (
        <FormSection title={ag('endpoint.regionCustom')} data-connect-group="custom">
          <FieldGroup>
            <ul className="flex flex-col p-0">
              {customConnections(caps).map((c, i) => {
                const v = customVendorOf(c)
                return (
                  <VendorRow
                    key={c.id}
                    vendor={v}
                    className={cn(i > 0 && HAIRLINE)}
                    connection={c}
                    onConnected={() => undefined}
                    manage={(conn) => <ConnectionManage vendor={v} method={methodsOf(v)[0]} connection={conn} />}
                  />
                )
              })}
            </ul>
          </FieldGroup>
        </FormSection>
      )}
      <FieldGroup>
        <button
          type="button"
          data-connect-other
          onClick={() => setManual(true)}
          className="flex min-h-11 w-full items-center gap-3 px-4 text-left text-base text-ink outline-none hover:bg-surface-hover focus-visible:focus-ring"
        >
          <span className="min-w-0 flex-1 truncate">{cx('otherRow')}</span>
          <ChevronRight size={ICON_SIZE.sm} aria-hidden className="shrink-0 text-ink-3" />
        </button>
      </FieldGroup>
      {manual && <CompatibleEndpoint onClose={() => setManual(false)} onSaved={() => setManual(false)} />}
    </div>
  )
}
