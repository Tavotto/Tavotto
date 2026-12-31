import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { msg, setLocale, LOCALE_LABELS, LOCALE_LANG_ATTR, LOCALE_MENU_ORDER, type Locale, t as translate } from '@/i18n'
import { useLocale } from '@/i18n/react'
import {
  ensureTutorialStatus,
  hasSampleProject,
  resetHints,
  resetTutorial,
  runTutorialEntry,
  tutorialEntry,
  useTutorialStore,
} from '@/lib/onboarding/tutorial'
import { useOnboardingStore } from '@/store/onboardingStore'
import { useProjectStore } from '@/store/projectStore'
import { THEME_PREFS, type ThemePref } from '@/lib/theme'
import { UI_SCALES } from '@/lib/uiScale'
import { isDesktop } from '@/lib/desktop'
import { isRightPinned, useUiStore } from '@/store/uiStore'
import { Ellipsis, Lightbulb, RotateCcw } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button, IconButton } from '../ui/Button'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { Kbd } from '../ui/Kbd'
import { Menu, MenuItem } from '../ui/Menu'
import { Segmented } from '../ui/Segmented'
import { Select } from '../ui/Select'
import { Toggle } from '../ui/Toggle'
import { SettingRow, settingRowLabelId } from './SettingRow'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`settings.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 通用（原「常规」+「界面」，2026-09-30 并页）。
 *
 * **四组**（2026-10-07 设计审计 §9.1）：外观、语言与布局 / 侧栏 / 画布 / 学习。
 *
 * **外观**（2026-10-07 暗色主题，审计 P2 #14）：跟随系统 / 浅色 / 深色，一个三档 `Segmented`，选完当场生效
 * （`uiStore.setTheme` → `<html data-theme>`）。说明一句话说清楚纸不变：画布上的页面与图是印刷品。此前首个分区没有标题，五颗相同的
 * 次级按钮里三颗是教程的——「开始教程」「重置教程项目」「重新显示操作提示」各占一行。现在教程是一行
 * （主动作 + ⋯：重置教程项目、重新显示操作提示），快捷键速查表与它同组（都是「学怎么用」）。
 *
 * **「界面看起来不对？」当场生效**：此前只删掉本机存的那一份、提示「刷新页面后生效」，而刷新之前的任何一次
 * 偏好写入（拖一下侧栏宽度）又会把旧值写回去。现在是 `uiStore.resetLayoutPrefs()`。
 *
 * **固定侧栏在当前窗口不生效时停用开关、就近说原因**：窄窗口里侧栏是盖在画布上的抽屉，固定这件事根本不成立
 * ——此前开关照样能拨，拨了什么都不发生。中等宽度只是「同时只能固定一侧」，开关照常可用，现状一句话。
 * 像素断点不写在界面上（真实断点在 `uiStore` 是 WIDE=1280 / MEDIUM=1024）。
 *
 * **这一页只有一个问号**（拖动联动：figure 坐标、twinx 孪生轴这类实现词确实解释了「为什么偏偏是这几个对象」，
 * 但那是技术帮助，界面这一层交给示意图）。
 */
export function GeneralSettings({ close }: { close: () => void }) {
  useTranslation('dialogs')
  return (
    <>
      <LanguageAndLayout />
      <Sidebars />
      <CanvasGroup />
      <Learning close={close} />
    </>
  )
}

const THEME_LABEL: Record<ThemePref, string> = {
  system: 'general.themeSystem',
  light: 'general.themeLight',
  dark: 'general.themeDark',
}

function LanguageAndLayout() {
  const locale = useLocale()
  const theme = useUiStore((s) => s.theme)
  const uiScale = useUiStore((s) => s.uiScale)
  return (
    <FormSection title={st('general.groupLanguage')}>
      <FieldGroup>
        <SettingRow label={st('general.theme')} data-settings-anchor="general.theme">
          <Segmented
            ariaLabel={st('general.theme')}
            data-testid="settings-theme"
            value={theme}
            onChange={(v) => useUiStore.getState().setTheme(v)}
            items={THEME_PREFS.map((v) => ({ value: v, label: st(THEME_LABEL[v]) }))}
          />
        </SettingRow>
        {/* 界面大小（反馈 TVM-PW9K）：整页缩放由壳做，浏览器里用浏览器自己的缩放、不出这一行。
            与上一行同宽，两颗分段控件左右边线对齐 */}
        {isDesktop() && (
          <SettingRow label={st('general.uiScale')} data-settings-anchor="general.uiScale">
            <Segmented
              className="min-w-[148px]"
              ariaLabel={st('general.uiScale')}
              data-testid="settings-ui-scale"
              value={String(uiScale)}
              onChange={(v) => {
                const next = UI_SCALES.find((s) => String(s) === v)
                if (next) useUiStore.getState().setUiScale(next)
              }}
              items={UI_SCALES.map((v) => ({ value: String(v), label: `${v}%` }))}
            />
          </SettingRow>
        )}
        {/*
          语言：选完立刻生效（i18next 的 languageChanged 会让整棵树重渲染），
          偏好写在独立的 tavotto.locale 里，不进任何文档或项目数据。
          十一门按 LOCALE_MENU_ORDER 排（简体、繁体、English 在前，其余按自称）；每项都用该语言自称，
          并标上 lang：读屏器按对应语言发音，日文、繁中选项用各自的字形（index.css 的 :lang 字体栈）。
        */}
        <SettingRow label={st('general.language')} data-settings-anchor="general.language">
          <Select
            className="w-full"
            ariaLabel={st('general.language')}
            value={locale}
            onChange={(v) => void setLocale(v as Locale)}
            options={LOCALE_MENU_ORDER.map((l) => ({
              value: l,
              label: <span lang={LOCALE_LANG_ATTR[l]}>{LOCALE_LABELS[l]}</span>,
              searchText: LOCALE_LABELS[l],
            }))}
          />
        </SettingRow>
        <SettingRow label={st('general.layout')} data-settings-anchor="general.layout">
          <Button
            variant="secondary"
            size="sm"
            data-settings-reset-layout
            onClick={() => {
              useUiStore.getState().resetLayoutPrefs()
              useUiStore.getState().setStatus(msg('settings.general.layoutReset', undefined, 'dialogs'), 'done')
            }}
          >
            {st('general.resetLayout')}
          </Button>
        </SettingRow>
      </FieldGroup>
    </FormSection>
  )
}

function Sidebars() {
  const layout = useUiStore((s) => s.layout)
  // 没表过态（null）时开关显示此刻的默认：≥1280 固定、更窄不固定；点一下才成为用户的显式值
  const leftPinned = useUiStore((s) => s.leftPinned ?? s.layout === 'wide')
  const rightPinned = useUiStore(isRightPinned)
  // 'wide' 两侧都能固定，没有限制可说；medium 互斥（开关照常可用）、narrow 是覆盖层（固定不成立，开关停用）。
  // 状态取自布局状态本身，不在这里第二次判窗口宽度
  const narrow = layout === 'narrow'
  const pinLimit = narrow
    ? st('sidebars.pinLimitedNarrow')
    : layout === 'medium'
      ? st('sidebars.pinLimitedMedium')
      : undefined
  // 限制对两行都成立，只在组头说一次
  return (
    <FormSection title={st('general.groupSidebars')} description={pinLimit}>
      <FieldGroup>
        <SettingRow
          label={st('sidebars.leftPinned')}
          controlId="setting-left-pinned"
          data-settings-anchor="general.leftPinned"
        >
          <Toggle
            aria-labelledby={settingRowLabelId('setting-left-pinned')}
            id="setting-left-pinned"
            checked={leftPinned}
            disabled={narrow}
            onChange={(v) => useUiStore.getState().setLeftPinned(v)}
          />
        </SettingRow>
        <SettingRow
          label={st('sidebars.rightPinned')}
          controlId="setting-right-pinned"
          data-settings-anchor="general.rightPinned"
        >
          <Toggle
            aria-labelledby={settingRowLabelId('setting-right-pinned')}
            id="setting-right-pinned"
            checked={rightPinned}
            disabled={narrow}
            onChange={(v) => useUiStore.getState().setRightPinned(v)}
          />
        </SettingRow>
      </FieldGroup>
    </FormSection>
  )
}

function CanvasGroup() {
  const withCompanions = useUiStore((s) => s.dragAxesWithCompanions)
  return (
    <FormSection title={st('general.groupCanvas')}>
      <FieldGroup>
        <SettingRow
          label={st('canvas.dragCompanions')}
          // 小问号里那句已经把色条轴 / 孪生轴说全了；行下的小示意图 2026-12-17 维护者定删去（孤零零一张小图，拉散卡片）
          help={st('canvas.companionsExplain')}
          controlId="setting-drag-companions"
          data-settings-anchor="general.dragCompanions"
        >
          <Toggle
            aria-labelledby={settingRowLabelId('setting-drag-companions')}
            id="setting-drag-companions"
            checked={withCompanions}
            onChange={(v) => useUiStore.getState().setCanvasPref({ dragAxesWithCompanions: v })}
          />
        </SettingRow>
      </FieldGroup>
    </FormSection>
  )
}

/**
 * 学习：新手教程一行（主动作 + ⋯）+ 快捷键速查表一行。
 *
 * 状态与动作都来自 `lib/onboarding/tutorial`——四个入口共用，这里不判状态。「重置教程项目」与「重新显示
 * 操作提示」是教程的低频动作，收进行尾 ⋯（审计 T38 当时把重置拆成单独一行，是为了不与主入口并排成两颗
 * 同权重的钮——收进菜单同样做到了这一点，而且不占一整行）。
 */
function Learning({ close }: { close: () => void }) {
  const status = useOnboardingStore((s) => s.status)
  const hintsOff = useOnboardingStore((s) => s.hintsOff)
  // 副本可能在磁盘上却不在最近列表里：设置页打开才问一次
  useEffect(() => {
    ensureTutorialStatus()
  }, [])
  // 「重置示例项目」只在示例项目真的存在时出现（三步教程本身不建项目，ADR 0136）
  const tutorialStatus = useTutorialStore((s) => s.status)
  const recent = useProjectStore((s) => s.recent)
  const project = useProjectStore((s) => s.project)
  const hasTutorial = hasSampleProject({ status: tutorialStatus }, { recent, project })
  // 只挡「重置示例项目」（示例项目的任何操作进行中，含元数据探测：重置要拿着元数据确认）。
  // 教程入口不看它——三步教程不碰后端，不该被这次探测或示例项目的操作挡住
  const sampleBusy = useTutorialStore((s) => s.busy != null)
  const entry = tutorialEntry(status)
  return (
    <FormSection title={st('general.groupLearning')}>
      <FieldGroup>
        <SettingRow label={st('tutorial.label')} data-settings-anchor="general.tutorial">
          <Button
            variant="secondary"
            size="sm"
            data-onboarding-anchor="settings-tutorial"
            onClick={() => {
              // 先关设置：教程层盖在工作台上，设置对话框不该叠在它上面
              close()
              void runTutorialEntry('settings')
            }}
          >
            {st(`tutorial.${entry}`)}
          </Button>
          <Menu
            align="end"
            width={220}
            trigger={
              <IconButton label={st('tutorial.more')} iconSize="sm" data-settings-tutorial-more>
                <Ellipsis size={ICON_SIZE.sm} aria-hidden />
              </IconButton>
            }
          >
            {hasTutorial && (
              <MenuItem
                icon={RotateCcw}
                disabled={sampleBusy}
                onSelect={() => {
                  close()
                  void resetTutorial()
                }}
              >
                {st('tutorial.reset')}
              </MenuItem>
            )}
            <MenuItem icon={Lightbulb} onSelect={() => resetHints()}>
              {st('tutorial.resetHints')}
            </MenuItem>
          </Menu>
        </SettingRow>
        <SettingRow label={st('tutorial.hints')} controlId="setting-hints" data-settings-anchor="general.hints">
          <Toggle
            aria-labelledby={settingRowLabelId('setting-hints')}
            id="setting-hints"
            checked={!hintsOff}
            onChange={(v) => useOnboardingStore.getState().setHintsOff(!v)}
          />
        </SettingRow>
        <SettingRow label={st('shortcuts.label')} data-settings-anchor="general.shortcuts">
          {/* 「按 ? 随时打开」原本是一段帮助文字。键位本身就是最短的说法——画成键帽
              （`Kbd`），键帽在**钮里**（全面打磨 D08） */}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              close()
              useUiStore.getState().setShortcutHelpOpen(true)
            }}
          >
            {st('shortcuts.open')}
            <Kbd>?</Kbd>
          </Button>
        </SettingRow>
      </FieldGroup>
    </FormSection>
  )
}
