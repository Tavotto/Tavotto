import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { msg, t as translate } from '@/i18n'
import { Ellipsis, Pipette, Plus, Trash2, X } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import {
  draftToData,
  extractFromManifest,
  extractPalette,
  groupedEntries,
  PAGE_PT_PROPS,
  presetEntries,
  profileToDraft,
  styleGroupLabel,
  styleRoleLabel,
  type StylePreset,
} from '@/lib/stylePresets'
import { panelScale } from '@/lib/preflight'
import { useDocumentStore } from '@/store/documentStore'
import { useProfileStore } from '@/store/profileStore'
import { profileName } from '@/lib/profileText'
import { panelRender, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { askConfirm, dialogCovered, useUiStore } from '@/store/uiStore'
import { propLabel } from './inspector/roles/registry'
import { FormRow } from './FormRow'
import { FormSection } from './ui/FormSection'
import { Button, IconButton } from './ui/Button'
import { Card } from './ui/Card'
import { Dialog } from './ui/Dialog'
import { Notice } from './ui/Notice'
import { Menu, MenuItem, MenuSeparator } from './ui/Menu'
import { ColorField, NumberField, TextInput } from './ui/Input'
import { Segmented } from './ui/Segmented'
import { Select } from './ui/Select'
import { Checkbox } from './ui/Checkbox'

/**
 * 论文样式：命名保存的排版规格，批量应用到面板 / 文档。
 *
 * 应用只写 override 与标注属性（一条历史，⌘Z 整体撤销），不写回源文件；
 * 想把结果烙进 figures 里的原图，仍走各面板自己的「写回原始文件」。
 *
 * ### 它是设置 / 导出之上的一步，不是叠在它们上面的第三层浮层（审计 T35）
 *
 * 带着一条样式打开时（`uiStore.stylesPresetId`）预选它；压在设置上打开时设置被盖住
 * 但没关（`dialogStack`），这里关掉就回到设置。没带预选而草稿又是空的，就选第一条
 * 已存样式——「空样式」与用户刚才点的那条是什么关系，不该让用户猜。
 *
 * **这里只编辑样式，不应用**（ADR 0081）：应用 = 让一张画布跟随一套样式，只在左栏「样式」
 * 面板底部那一处（`store/styleBinding.bindCanvasStyle`）。这里存下的改动，跟随这套样式的
 * 画布会自己跟上（按内容不等判断）。此前这里的「应用到 当前图 / 选中 / 同脚本 / 整个文档」
 * 是与之并存的第二套应用流程，已删。
 */
/** 本对话框的文案在 dialogs:style.* 下 */
const sd = (key: string, values?: Record<string, unknown>) =>
  translate(`style.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * ⋯ 的可达名**刻意读设置页那一份**（`dialogs:profiles.more`）：同一份样式库在两处
 * 有同一颗 ⋯，名字得是同一个字——在这里另写一句同义词就是审计 T43 记的那种分叉
 * （与 `settings/ExportSettings` 读导出对话框的 key 同一条纪律）。
 */
const moreLabel = () => translate('profiles.more', { ns: 'dialogs' })

export function StyleDialog() {
  const { t } = useTranslation(['dialogs', 'common'])
  const open = useUiStore((s) => s.stylesOpen)
  const presetId = useUiStore((s) => s.stylesPresetId)
  const covered = useUiStore((s) => dialogCovered(s.dialogStack, 'styles'))
  const setOpen = useUiStore((s) => s.setStylesOpen)

  // 清单的唯一持有者是 profileStore（磁盘细节全在后端 engine/profilestore.py）。
  // 这里只把它翻译成"编辑草稿"，并且**只在打开时拉一次**。
  const records = useProfileStore((s) => s.styles)
  const storeError = useProfileStore((s) => s.error)
  const saved = useMemo(() => records.map(profileToDraft), [records])
  const readOnlyIds = useMemo(
    () => new Set(records.filter((r) => r.read_only).map((r) => r.id)),
    [records],
  )
  const nameOf = (preset: StylePreset) => {
    const rec = records.find((r) => r.id === preset.id)
    return rec ? profileName(rec) : preset.name
  }

  const [draft, setDraft] = useState<StylePreset>(EMPTY)
  /**
   * 草稿是从哪一版起改的（选中 / 存下 / 新建那一刻的样子）。草稿与它不同 = 有没存的改动：
   * 切样式、新建、关对话框之前先问一句，footer 的「保存」升为主按钮（设计审计 2026-10-07 §10.2）。
   */
  const [baseline, setBaseline] = useState<StylePreset>(EMPTY)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline)
  /** 换一份草稿：草稿与基线一起换（深拷贝，编辑不回写到清单里的那一份） */
  const load = (next: StylePreset) => {
    setDraft(structuredClone(next))
    setBaseline(structuredClone(next))
  }
  /**
   * 要离开一份脏草稿时**就地**问（2026-10-07 设计审计 §10.2）：不再在对话框上面再叠一层确认框，
   * 而是在页脚正上方（`Dialog status`，不随正文滚）出一条警示「有未保存的修改」+「继续编辑」「放弃修改」。
   * 记下的是用户刚才想做的那件事；「放弃修改」才去做，「继续编辑」/ Esc 什么都不动。
   */
  const [pendingLeave, setPendingLeave] = useState<(() => void) | null>(null)
  /** 草稿干净就直接做；脏了先记下、就地问 */
  const guarded = (action: () => void) => {
    if (!dirty) return action()
    setPendingLeave(() => action)
  }
  const keepEditing = () => setPendingLeave(null)
  const discardAndContinue = () => {
    const action = pendingLeave
    setPendingLeave(null)
    action?.()
  }

  /** 切到库里的另一份：草稿整份换掉 */
  const pick = (id: string) => {
    if (id === draft.id) return
    const next = saved.find((s) => s.id === id)
    if (!next) return
    guarded(() => load(next))
  }
  const startNew = () => guarded(() => load(EMPTY))
  /** 关对话框：放弃的改动退回基线，下次打开不再带着它 */
  const close = () =>
    guarded(() => {
      setDraft(structuredClone(baseline))
      setOpen(false)
    })
  const onOpenChange = (v: boolean) => (v ? setOpen(true) : close())
  /** 选中的这一份删得掉吗：内置只读那几份不行（`reason` 会把原因说出来） */
  const deletable = !!draft.id && !readOnlyIds.has(draft.id)
  const removeCurrent = async () => {
    const id = draft.id
    if (!id || readOnlyIds.has(id)) return
    const name = nameOf(draft)
    if (
      !(await askConfirm({
        title: msg('style.deleteTitle', { name }, 'dialogs'),
        body: msg('style.deleteBody', undefined, 'dialogs'),
        confirmLabel: msg('actions.delete', undefined, 'common'),
        danger: true,
      }))
    ) {
      return
    }
    await useProfileStore.getState().remove('style', id)
    load(EMPTY)
  }
  /** 本对话框自己的报错优先，其次是清单那一层的（拉取失败 / 并发撞车）。 */
  const shownError = error ?? storeError?.message ?? null

  useEffect(() => {
    if (!open) return
    setError(null)
    setPendingLeave(null)
    useProfileStore.getState().clearError()
    void useProfileStore.getState().load()
  }, [open])

  /**
   * 打开时预选一次：带了 `presetId` 就选它，没带而草稿是空的就选第一条已存样式。
   * 清单可能晚于打开那一刻到达（`load()`），所以盯着 `saved` 重试，选中过一次
   * 就不再动——用户之后点别的、点「新建样式」都是他的事。
   */
  const preselected = useRef(false)
  useEffect(() => {
    if (!open) {
      preselected.current = false
      return
    }
    if (preselected.current) return
    const want =
      (presetId ? saved.find((s) => s.id === presetId) : undefined) ??
      (isEmptyDraft(draft) ? saved[0] : undefined)
    if (!want) return
    preselected.current = true
    load(want)
  }, [open, presetId, saved, draft])

  const doc = useDocumentStore((s) => s.doc)
  const canvases = useDocumentStore((s) => s.canvases)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const selectedIds = useSelectionStore((s) => s.ids)
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  // 变体分键之后取 manifest 必须带上面板本身（同文件的两个副本各有各的）
  const byKey = useRenderStore((s) => s.byKey)
  const latest = useRenderStore((s) => s.latest)

  // 「当前面板」：图内编辑中的面板优先，否则选区里最后选中的脚本面板
  const primaryPanel = useMemo(() => {
    const pick = (id: string | null | undefined) => {
      const o = id ? doc.objects.find((x) => x.id === id) : undefined
      return o?.type === 'panel' && o.script ? o : null
    }
    return (
      pick(elementPanelId) ??
      pick([...selectedIds].reverse().find((id) => pick(id))) ??
      null
    )
  }, [doc.objects, elementPanelId, selectedIds])

  const primaryManifest = primaryPanel
    ? (panelRender({ byKey, latest }, primaryPanel)?.manifest ?? null)
    : null

  const extract = () => {
    if (!primaryManifest) return
    setDraft((d) => ({
      ...d,
      // 提取的是**页面上**的 pt（× 这张面板的缩放比）：样式里的数字与预检量的同一个东西
      element: extractFromManifest(primaryManifest, primaryPanel ? panelScale(primaryPanel) : 1),
      pt_basis: 'page',
      palette: extractPalette(primaryManifest),
    }))
  }

  /**
   * 存盘。**内置样式只读**——在它上面按保存时另存为一份用户样式（这正是
   * 「改内置」的正确出口），而不是弹一句"不能改"把用户挡在原地。
   */
  const save = async () => {
    const name = draft.name.trim()
    if (!name) {
      setError(sd('nameRequired'))
      return
    }
    setBusy(true)
    setError(null)
    const api = useProfileStore.getState()
    const editable = !!draft.id && !readOnlyIds.has(draft.id)
    const stored = editable
      ? ((await api.save('style', draft.id!, draftToData({ ...draft, name }))) &&
        (await api.rename('style', draft.id!, name)))
      : await api.create('style', name, draftToData({ ...draft, name }))
    setBusy(false)
    if (!stored) {
      const err = useProfileStore.getState().error
      setError(err ? err.message : sd('saveFailed'))
      return
    }
    load(profileToDraft(stored))
    // 就地那一问（「放弃修改？」）开着时用户点了页脚「保存」：没有可放弃的了，问题作废。
    // 不能留着——记下的离开动作闭包里是**存之前**的基线，事后点「放弃修改」会把草稿退回旧样子、
    // 下次打开它对着新基线显示「未保存」，再存一次就把刚存的盖掉。也不替用户接着离开：
    // 他点的是「保存」不是「保存并关闭」，草稿干净了，再点关闭 / 别的样式就直接走。
    setPendingLeave(null)
    useUiStore.getState().setStatus(msg('style.saved', { name: profileName(stored) }, 'dialogs'), 'done')
  }

  const entries = presetEntries(draft)
  const groups = groupedEntries(draft)
  // 没有任何已存样式、草稿也是空的 → 单栏空状态，不画空列表和空影响范围框
  const draftHasContent =
    entries.length > 0 || !!draft.palette?.length || !!draft.annotation || !!draft.subLabel || !!draft.page
  const empty = saved.length === 0 && !draftHasContent

  if (empty) {
    return (
      <Dialog
        open={open}
        onOpenChange={onOpenChange}
        onEscape={close}
        title={sd('title')}
        size="md"
        busy={busy}
        covered={covered}
        anchor="styles"
        footer={{
          secondary: (
            <Button variant="secondary" size="lg" onClick={close}>
              {t('common:actions.close')}
            </Button>
          ),
          primary: (
            <Button
              variant="primary"
              size="lg"
              disabled={!primaryManifest}
              title={primaryManifest ? undefined : sd('needPanel')}
              onClick={extract}
            >
              <Pipette size={ICON_SIZE.sm} />
              {sd('extract')}
            </Button>
          ),
        }}
      >
        <div className="flex flex-col gap-3">
          <p className="text-ink-2">{sd('emptyBody')}</p>
          {shownError && <Notice tone="danger">{shownError}</Notice>}
        </div>
      </Dialog>
    )
  }

  // 右侧的影响摘要：这份样式管几项、配色几色、标注 / 序号 / 页面尺寸，以及这份文档里有几张画布跟随它
  const following = draft.id ? followingCanvases(canvases, activeCanvasId, doc, draft.id) : 0

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      // Esc 的安全答案：关（脏了就地问）；那一问开着时 Esc = 继续编辑
      onEscape={pendingLeave ? keepEditing : close}
      title={sd('title')}
      size="xl"
      /* 固定高：字段清单在中间滚，样式库与底部的应用范围不随内容高低跳动 */
      height="640px"
      busy={busy}
      covered={covered}
      anchor="styles"
      status={
        pendingLeave && (
          <div className="md:ml-auto md:w-[420px] md:max-w-full">
            <Notice
              tone="warn"
              data-style-discard
              action={
                <>
                  <Button variant="ghost" size="sm" data-style-discard-keep onClick={keepEditing}>
                    {t('dialogs:draftGuard.keepEditing')}
                  </Button>
                  <Button variant="danger-tinted" size="sm" data-style-discard-confirm onClick={discardAndContinue}>
                    {t('dialogs:draftGuard.discard')}
                  </Button>
                </>
              }
            >
              {t('dialogs:draftGuard.title')}
            </Notice>
          </div>
        )
      }
      footer={{
        // 左边一颗「未保存」的点：改了什么都看得见，不必等到关的时候才知道
        start: dirty ? (
          <span className="type-meta flex items-center gap-1.5" data-style-dirty>
            <span aria-hidden className="size-1.5 rounded-full bg-accent" />
            {sd('unsaved')}
          </span>
        ) : undefined,
        secondary: (
          <Button variant="secondary" size="lg" onClick={close}>
            {t('common:actions.close')}
          </Button>
        ),
        /* 保存在 footer（设计审计 2026-10-07 §10.2）：有没存的改动时它是这一层唯一的
           主按钮，与「关闭会问要不要放弃」配成一对；没改时退回次按钮——内置样式上照样
           按得动（另存为一份用户样式）。此前它是名称行尾一颗小次按钮，改完找不到 */
        primary: (
          <Button
            variant={dirty ? 'primary' : 'secondary'}
            size="lg"
            loading={busy}
            data-style-save
            onClick={() => void save()}
          >
            {t('common:actions.save')}
          </Button>
        ),
      }}
    >
      {/*
        一栏：样式库收成顶部一行，编辑器铺满 920（全面打磨 D23）。此前左边一列 176px
        只放一行「默认样式」加一颗「+ 新建样式」——两三份配置不值一整列，而设置 › 样式页
        两天前刚把同一份库收成了一行，同一份东西两种形态。这里与那边同形：一份时只写名字、
        二到四份是分段选择器、再多换下拉，新建 / 提取 / 删除收进行尾的 ⋯。
        应用范围与影响仍在**底部**自成一段（2026-09-13 审计 B25）。
      */}
      <div className="flex h-full min-w-0 gap-4">
      <div className="flex h-full min-w-0 flex-1 flex-col gap-2">
          <FormRow label={sd('savedStyles')}>
            {saved.length === 0 ? (
              <span className="type-meta min-w-0 flex-1">{sd('noSavedStyles')}</span>
            ) : saved.length === 1 ? (
              /* 只有一份时没有可选的：写名字就够了，一格的分段选择器读作坏掉的控件 */
              <span className="min-w-0 flex-1 truncate text-ink">{nameOf(saved[0])}</span>
            ) : saved.length <= LIBRARY_AS_SEGMENTED ? (
              <Segmented<string>
                ariaLabel={sd('savedStyles')}
                className="min-w-0 flex-1"
                value={draft.id ?? null}
                onChange={pick}
                items={saved.map((s) => ({ value: s.id ?? '', label: nameOf(s) }))}
              />
            ) : (
              <Select
                ariaLabel={sd('savedStyles')}
                className="min-w-0 flex-1"
                value={draft.id ?? ''}
                onChange={pick}
                options={saved.map((s) => ({ value: s.id ?? '', label: nameOf(s) }))}
              />
            )}
            <Menu
              align="end"
              trigger={
                <IconButton label={moreLabel()} iconSize="sm">
                  <Ellipsis size={ICON_SIZE.sm} aria-hidden />
                </IconButton>
              }
            >
              <MenuItem icon={Plus} onSelect={startNew}>
                {sd('newStyle')}
              </MenuItem>
              <MenuItem
                icon={Pipette}
                disabled={!primaryManifest}
                reason={primaryManifest ? undefined : sd('extractNeedPanel')}
                onSelect={extract}
              >
                {sd('extract')}
              </MenuItem>
              {/* 内置只读那几份删不掉：给出**不可用的原因**，不是一颗按了没反应的钮 */}
              <MenuSeparator />
              <MenuItem
                icon={Trash2}
                danger
                disabled={!deletable}
                reason={deletable ? undefined : sd('deleteBuiltinReason')}
                onSelect={() => void removeCurrent()}
              >
                {t('common:actions.delete')}
              </MenuItem>
            </Menu>
          </FormRow>

          {/* 名称也是一行表单（全面打磨 D24）：此前是一个 513 宽、没有标签的框，
              占位文案是它唯一的提示，旁边并排两颗带图标的 secondary，与 footer 的
              主钮抢分量。图标去掉，留给 footer 那一颗；行尾那颗「保存」也挪进了
              footer（设计审计 2026-10-07 §10.2） */}
          <FormRow label={sd('nameLabel')}>
            <TextInput
              value={draft.name}
              onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
              placeholder={sd('namePlaceholder')}
              className="min-w-0 flex-1"
            />
          </FormRow>

          {/* 字段清单：靠组头与留白分区，不套边框（宪法第八节「少用容器」） */}
          <div className="min-h-0 flex-1 overflow-y-auto" data-style-entries>
            {groups.length === 0 && !draft.palette?.length ? (
              <p className="py-2 text-ink-3">{sd('emptyDraft')}</p>
            ) : (
              <div className="flex flex-col gap-4">
                {groups.map(({ group, entries: list }) => (
                  <FormSection key={group} data-style-group={group} title={styleGroupLabel(group)} className="gap-0">
                    <div className="flex flex-col gap-0.5">
                      {list.map((en, i) => (
                        <div key={`${en.role}.${en.prop}`}>
                          {/* 角色是**组内的小标**，不是行里的第一列（全面打磨 D25）：
                              此前一行是「角色 64 + 属性 80 + 控件 224 + × 28」四列，
                              两个标签两档灰、都 11px，与导出对话框的 80px 单标签列不是
                              一副；同角色的后续行角色列还留空，右缘参差。现在行只剩
                              「属性 ‖ 控件 ×」，走共用的 `FormRow` */}
                          {(i === 0 || list[i - 1].role !== en.role) && (
                            <p className="type-section flex h-7 items-end" data-style-role={en.role}>
                              {styleRoleLabel(en.role)}
                            </p>
                          )}
                          <FormRow label={propLabel(en.prop, en.role)}>
                            {/* 值一列 224px：字体名（Times New Roman）完整可读 */}
                            <div className="w-56 shrink-0">
                              <EntryEditor
                                prop={en.prop}
                                value={en.value}
                                onChange={(v) =>
                                  setDraft((d) => ({
                                    ...d,
                                    element: {
                                      ...d.element,
                                      [en.role]: { ...d.element[en.role], [en.prop]: v },
                                    },
                                  }))
                                }
                              />
                            </div>
                            {/* × 的动作说全：从这份样式里移除这一项（样式不再管它），
                                不是删对象、也不是关掉什么 */}
                            <IconButton
                              iconSize="sm"
                              className="shrink-0 text-ink-3"
                              label={sd('removeEntryNamed', {
                                role: styleRoleLabel(en.role),
                                prop: propLabel(en.prop, en.role),
                              })}
                              onClick={() =>
                                setDraft((d) => {
                                  const role = { ...d.element[en.role] }
                                  delete role[en.prop]
                                  const element = { ...d.element, [en.role]: role }
                                  if (!Object.keys(role).length) delete element[en.role]
                                  return { ...d, element }
                                })
                              }
                            >
                              <X size={ICON_SIZE.sm} />
                            </IconButton>
                          </FormRow>
                        </div>
                      ))}
                    </div>
                  </FormSection>
                ))}

                {!!draft.palette?.length && (
                  <FormSection data-style-group="palette" title={sd('paletteTitle')}>
                    <div className="flex flex-wrap items-center gap-1">
                      {draft.palette.map((c, i) => (
                        <span key={i} className="flex items-center gap-0.5">
                          <ColorField
                            ariaLabel={sd('paletteSwatchAria', { index: i + 1 })}
                            value={c}
                            onChange={(v) =>
                              setDraft((d) => ({
                                ...d,
                                palette: d.palette!.map((x, j) => (j === i ? v : x)),
                              }))
                            }
                          />
                          <IconButton
                            iconSize="sm"
                            className="text-ink-3"
                            label={sd('removeColor')}
                            onClick={() =>
                              setDraft((d) => ({
                                ...d,
                                palette: d.palette!.filter((_, j) => j !== i),
                              }))
                            }
                          >
                            <X size={ICON_SIZE.xs} />
                          </IconButton>
                        </span>
                      ))}
                    </div>
                  </FormSection>
                )}
              </div>
            )}

            <FormSection className="mt-4 gap-0" data-style-group="annotation" title={sd('annotationGroup')}>
              <TextStylePart
                label={sd('annotationText')}
                boldByDefault={false}
                value={draft.annotation}
                onChange={(v) => setDraft((d) => ({ ...d, annotation: v }))}
              />
              <TextStylePart
                label={sd('subLabel')}
                boldByDefault
                value={draft.subLabel}
                onChange={(v) => setDraft((d) => ({ ...d, subLabel: v }))}
              />
              <label className="flex h-7 items-center gap-1.5 text-ink-2">
                <Checkbox
                  aria-label={sd('includePageSize')}
                  checked={!!draft.page}
                  onChange={(e) =>
                    setDraft((d) => ({
                      ...d,
                      page: e.target.checked ? { ...useDocumentStore.getState().doc.page } : undefined,
                    }))
                  }
                />
                <span>
                  {sd('includePageSize')}
                  {draft.page ? sd('pageSizeSuffix', { w: draft.page.w, h: draft.page.h }) : ''}
                </span>
              </label>
            </FormSection>
          </div>

          {shownError && <Notice tone="danger">{shownError}</Notice>}
      </div>
      <ImpactSummary draft={draft} following={following} />
      </div>
    </Dialog>
  )
}

/** 这份文档里有几张画布**跟随**这份样式（脱离了的不算；活动画布读此刻的 doc） */
function followingCanvases(
  canvases: { id: string; style?: { id: string; detached?: true } }[],
  activeCanvasId: string,
  doc: { style?: { id: string; detached?: true } },
  styleId: string,
): number {
  return canvases.filter((c) => {
    const st = c.id === activeCanvasId ? doc.style : c.style
    return !!st && st.id === styleId && !st.detached
  }).length
}

/**
 * 右栏的影响摘要（2026-10-07 设计审计 §10.2）：一张浅底卡，回答「存下这份会影响什么」——
 * 它管几项、几种颜色、标注 / 序号 / 页面尺寸管不管，以及这份文档里有几张画布在跟随它
 * （跟随的画布会自己跟上存下的改动，ADR 0081）。只读、只是数，不是第二个编辑器。
 */
function ImpactSummary({ draft, following }: { draft: StylePreset; following: number }) {
  useTranslation('dialogs')
  const rows: { key: string; label: string; value: string }[] = [
    { key: 'entries', label: sd('impact.entries'), value: String(presetEntries(draft).length) },
    { key: 'palette', label: sd('impact.palette'), value: String(draft.palette?.length ?? 0) },
    { key: 'annotation', label: sd('annotationText'), value: sd(draft.annotation ? 'impact.on' : 'impact.off') },
    { key: 'subLabel', label: sd('subLabel'), value: sd(draft.subLabel ? 'impact.on' : 'impact.off') },
    {
      key: 'page',
      label: sd('impact.page'),
      value: draft.page ? sd('impact.pageSize', { w: draft.page.w, h: draft.page.h }) : sd('impact.off'),
    },
  ]
  return (
    <Card appearance="subtle" className="flex w-52 shrink-0 flex-col gap-3 self-start" data-style-impact>
      <h3 className="type-section">{sd('impact.title')}</h3>
      <dl className="flex flex-col gap-1.5 text-sm">
        {rows.map((r) => (
          <div key={r.key} className="flex items-baseline justify-between gap-2">
            <dt className="text-ink-2">{r.label}</dt>
            <dd className="tabular-nums text-ink">{r.value}</dd>
          </div>
        ))}
      </dl>
      <p className="type-caption" data-style-following={following}>
        {draft.id ? sd('impact.following', { count: following }) : sd('impact.unsavedDraft')}
      </p>
    </Card>
  )
}

/**
 * 库里几份以内还用分段选择器（与设置 › 样式页同一个数，全面打磨 D23）。
 * 再多就换下拉：五格以上的分段在 920 宽里每格只剩一个词。
 */
const LIBRARY_AS_SEGMENTED = 4

/** 新建的样式一律按页面 pt 记数字（`StyleProfileData.pt_basis`） */
const EMPTY: StylePreset = { name: '', element: {}, pt_basis: 'page' }

/** 草稿是不是一张白纸（没名字、没条目、没配色、没标注 / 序号 / 页面尺寸） */
function isEmptyDraft(d: StylePreset): boolean {
  return (
    !d.id &&
    !d.name &&
    Object.keys(d.element).length === 0 &&
    !d.palette?.length &&
    !d.annotation &&
    !d.subLabel &&
    !d.page
  )
}

/** 已知枚举 prop 的选项；其余按值类型渲染 */
const ENUM_OPTIONS: Record<string, string[]> = {
  direction: ['out', 'in', 'inout'],
  weight: ['normal', 'bold'],
  fontfamily: ['serif', 'sans-serif', 'Times New Roman', 'Arial', 'Helvetica'],
}

function EntryEditor({
  prop,
  value,
  onChange,
}: {
  prop: string
  value: unknown
  onChange: (v: unknown) => void
}) {
  if (typeof value === 'boolean')
    return <Checkbox aria-label={propLabel(prop)} checked={value} onChange={(e) => onChange(e.target.checked)} />
  if (typeof value === 'number') {
    // `fill`：数字框铺满 224 的控件列，与同一列的下拉右缘对齐（全面打磨 D25）；
    // 此前它只有 44 宽，一列控件的右缘参差不齐。
    // `precision={2}`：线宽档位是 0.75 这种两位小数，默认一位会把它显示成 0.8
    // 而写进去的是 0.75——框里的数与文档里的数不是同一个（2026-09-24 实测）。
    // 以 pt 计的量带单位：样式里的数字是页面上读者量到的 pt（`PAGE_PT_PROPS`）
    return (
      <NumberField
        value={value}
        step={prop.includes('size') ? 0.5 : 0.1}
        precision={2}
        unit={PAGE_PT_PROPS.has(prop) ? 'pt' : undefined}
        ariaLabel={propLabel(prop)}
        fill
        onChange={onChange}
      />
    )
  }
  if (typeof value === 'string' && /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(value)) {
    return <ColorField ariaLabel={propLabel(prop)} value={value} onChange={onChange} />
  }
  const options = ENUM_OPTIONS[prop]
  if (options && typeof value === 'string') {
    const opts = options.includes(value) ? options : [value, ...options]
    return (
      <Select
        value={value}
        onChange={onChange}
        options={opts.map((o) => ({ value: o, label: o }))}
        // 可达名是本地化的属性名，不是 `fontfamily` / `weight` / `direction` 这种原始键
        ariaLabel={propLabel(prop)}
      />
    )
  }
  return (
    <TextInput
      value={String(value ?? '')}
      aria-label={propLabel(prop)}
      onChange={(e) => onChange(e.target.value)}
    />
  )
}

/** 标注 / 序号标签的字号加粗颜色小节 */
function TextStylePart({
  label,
  boldByDefault,
  value,
  onChange,
}: {
  label: string
  /**
   * 打开时是否默认加粗。以前是拿 `label.includes('序号')` 判的——那是把
   * **界面文案**当逻辑用，换成英文界面之后序号标签就不再默认加粗了。
   */
  boldByDefault: boolean
  value: { sizePt?: number; bold?: boolean; italic?: boolean; color?: string } | undefined
  onChange: (v: { sizePt?: number; bold?: boolean; italic?: boolean; color?: string } | undefined) => void
}) {
  useTranslation('dialogs')
  return (
    <div>
      <label className="flex h-7 items-center gap-1.5 text-ink-2">
        <Checkbox
          aria-label={label}
          checked={!!value}
          onChange={(e) =>
            onChange(e.target.checked ? { sizePt: 9, bold: boldByDefault, color: '#000000' } : undefined)
          }
        />
        {label}
      </label>
      {value && (
        <div className="mb-1 flex items-center gap-1.5 pl-7">
          <NumberField
            value={value.sizePt ?? 9}
            min={4}
            max={24}
            step={0.5}
            unit="pt"
            onChange={(v) => onChange({ ...value, sizePt: v })}
          />
          <label className="flex items-center gap-1.5 text-sm text-ink-2">
            <Checkbox
              aria-label={sd('bold')}
              checked={!!value.bold}
              onChange={(e) => onChange({ ...value, bold: e.target.checked })}
            />
            {sd('bold')}
          </label>
          <ColorField
            ariaLabel={sd('textColorAria')}
            value={value.color ?? '#000000'}
            onChange={(v) => onChange({ ...value, color: v })}
          />
        </div>
      )}
    </div>
  )
}
