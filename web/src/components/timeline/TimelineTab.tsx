import { useTranslation } from 'react-i18next'
import { useTimelineStore } from '@/store/timelineStore'
import { Segmented } from '../ui/Segmented'
import { TimelinePanel } from '../VersionDialog'
import { EditList } from './EditList'

/** 右栏「时间线」页签：整份排版的历史版本 | 当前这张图的修改清单 */
export function TimelineTab() {
  const { t } = useTranslation('inspector')
  const view = useTimelineStore((s) => s.view)
  const setView = useTimelineStore((s) => s.setView)
  return (
    <>
      <div className="shrink-0 px-3 pt-2" data-timeline-view={view}>
        <Segmented
          ariaLabel={t('timelineView.label')}
          value={view}
          onChange={setView}
          items={[
            { value: 'versions', label: t('timelineView.versions') },
            { value: 'edits', label: t('timelineView.edits') },
          ]}
        />
      </div>
      {view === 'edits' ? <EditList /> : <TimelinePanel />}
    </>
  )
}
