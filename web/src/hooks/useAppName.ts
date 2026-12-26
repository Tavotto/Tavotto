import { PRODUCT_NAME } from '@/lib/brand'
import { useUpdateStore } from '@/store/updateStore'

/**
 * 界面上「应用名」该写什么（ADR 0234）：测试版叫「Tavotto Beta」，正式版就是产品名。
 * 通道归后端判，这里取它报的 `app_name`；还没拿到状态时按产品名。
 * 只用在应用自己的名字旁（标 + 名字）；文案、导出与项目包格式照用 `PRODUCT_NAME`。
 */
export const useAppName = (): string => useUpdateStore((s) => s.status?.app_name) ?? PRODUCT_NAME
