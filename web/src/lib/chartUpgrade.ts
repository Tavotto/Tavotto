import { formatMessage, msg } from '@/i18n'
import { formatTime } from '@/i18n/format'
import { takeProjectCheckpoint } from '@/lib/timelineCheckpoint'
import type { ProjectDocument } from '@/types/document'
import { ReadableError } from '@/lib/chartErrorText'

/** ADR 0182 §3. The timeline can reuse an identical checkpoint, including for an empty canvas. */
export async function checkpointChartUpgrade(project: ProjectDocument) {
  const result = await takeProjectCheckpoint({
    auto: true,
    name: formatMessage(msg('chartBind.beforeUpgrade', { time: formatTime(Date.now()) }, 'workspace')),
    programName: true,
    allowEmpty: true,
  }, project)
  // A deduplicated save also returns the id of the existing version.
  if (!result?.version?.id) throw new ReadableError(formatMessage(msg('topbar.saveError', undefined, 'workspace')))
}
