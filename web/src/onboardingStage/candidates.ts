/**
 * 舞台夹具里的那一份数据与四张备选：新手引导左边的选项和右边舞台读的是**同一份**（`fixtures/candidates.json`，由
 * `scripts/gen_onboarding_stage_fixture.py` 从同一批快照写出），「推荐」也照真产品的规则——第一张（`CandidateStage` 的 `items[0]`）。
 * 缩略图是同一批后端真画的 PNG。只引这份小 JSON 与图片地址，不引快照与任何 store（主应用里 import 它不会把舞台的东西带进来）。
 */
import data from './fixtures/candidates.json'

const THUMBS = import.meta.glob<string>('./fixtures/thumb-*.png', { query: '?url', import: 'default', eager: true })
const D = data as { table: string; candidates: { id: string; title_code: string; why_code: string; error: string | null }[] }

export const STAGE_CANDIDATES = D.candidates.map((c) => ({ ...c, thumb: THUMBS[`./fixtures/thumb-${c.id}.png`] ?? '' }))

/** 真产品的「推荐」：第一张 */
export const STAGE_RECOMMENDED = STAGE_CANDIDATES[0]?.title_code ?? null

/** 那份数据的文件名 */
export const STAGE_TABLE = D.table

/** 脚本路那份示例脚本的文件名：随包模板 `resources/onboarding_stage/script/fig1_kinetics.py`，与引擎 `onboardingstage.PREWARM_FIGURE['script']` 同名 */
export const STAGE_SCRIPT = 'fig1_kinetics.py'

/** 精修一站的两种「名称 (单位)」写法：与抓取脚本 `web/scripts/onboarding-stage-capture-story.cjs` 的 LABELS 同序（E1 / E2） */
export const STAGE_YLABELS = ['Conversion (–)', 'Conversion α (–)'] as const
