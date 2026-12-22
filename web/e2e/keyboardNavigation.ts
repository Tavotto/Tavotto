import { test } from '@playwright/test'

/** 按钮间的键盘导航。WebKit 的默认 Tab 会跳过按钮，Option+Tab 遍历全部控件。 */
export const tabKey = () => (test.info().project.name.includes('webkit') ? 'Alt+Tab' : 'Tab')
