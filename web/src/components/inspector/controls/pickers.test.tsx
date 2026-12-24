/**
 * 视觉选择器矩阵：当前值 / 点击更新 / 键盘 / 未知值 fallback / aria 语义。
 * 写入值必须是 Matplotlib 原始 enum——这里逐个钉住。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ArrowHeadPicker, ArrowStylePicker } from './ArrowPickers'
import { ColormapPicker } from './ColormapPicker'
import { colormapGradient, COLORMAP_STOPS } from './colormapStops'
import { HatchPicker } from './HatchPicker'
import { LegendPositionPicker } from './LegendPositionPicker'
import { LineStylePicker } from './LineStylePicker'
import type { MarkerShape } from '@/lib/api'
import { MarkerPicker } from './MarkerPicker'
import { tipLabelOf } from './OptionGrid'
import { TickAndSpineDiagram, type TickSpineAdapter } from './TickAndSpineDiagram'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

let root: Root | null = null
let host: HTMLDivElement

async function mount(ui: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root!.render(<TooltipProvider>{ui}</TooltipProvider>)
  })
}

afterEach(async () => {
  await act(async () => {
    root?.unmount()
  })
  root = null
  document.body.innerHTML = ''
})

/** radio 一律全 document 找：Popover 里的选项挂在 portal 上 */
const radios = () => Array.from(document.querySelectorAll<HTMLElement>('[role="radio"]'))
/**
 * 线型选择器（组件工作台批次起）是「触发按钮 + 弹出的 OptionGrid」：radio 只在
 * 弹层打开后才进 DOM。**先打开再量**——不打开的话 `radios()` 是空数组，遍历
 * 它的断言全是恒真。
 */
const openLineStyle = async (label = '线型') => {
  // 触发器与 MarkerPicker 同一副（Radix Popover.Trigger 给它 aria-haspopup="dialog"）
  const trigger = document.querySelector<HTMLButtonElement>(
    `button[aria-haspopup="dialog"][aria-label="${label}"]`,
  )
  expect(trigger, '线型触发按钮不见了').toBeTruthy()
  await act(async () => {
    trigger!.click()
  })
}
const radioByLabel = (label: string) =>
  radios().find((r) => r.getAttribute('aria-label') === label)

describe('LineStylePicker', () => {
  it('当前值 aria-checked，点击写回原始 enum', async () => {
    const onChange = vi.fn()
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={onChange} ariaLabel="线型" />,
    )
    await openLineStyle()
    expect(radioByLabel('实线')?.getAttribute('aria-checked')).toBe('true')
    await act(async () => {
      radioByLabel('虚线')!.click()
    })
    expect(onChange).toHaveBeenCalledWith('--')
  })

  it('每个选项都有真实线段预览（SVG），不是纯文字编码', async () => {
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={() => {}} ariaLabel="线型" />,
    )
    await openLineStyle()
    for (const r of radios()) expect(r.querySelector('svg line')).toBeTruthy()
  })

  it('自定义 dash 不丢失：在选项里、保持选中；内部数值只留在 data-code，不写进名字', async () => {
    const onChange = vi.fn()
    await mount(
      <LineStylePicker
        value="(0, (1, 2))"
        options={['-', '--', ':', '-.']}
        onChange={onChange}
        ariaLabel="线型"
      />,
    )
    await openLineStyle()
    const custom = radios().find((r) => r.getAttribute('aria-checked') === 'true')!
    expect(custom.getAttribute('data-code')).toBe('(0, (1, 2))')
    expect(custom.getAttribute('aria-label')).toBe('自定义线型')
  })

  it('「None」= 不画线：写「无」，不当成自定义线型', async () => {
    await mount(<LineStylePicker value="None" options={['-', '--']} onChange={vi.fn()} ariaLabel="线型" />)
    await openLineStyle()
    const none = radios().find((r) => r.getAttribute('aria-checked') === 'true')!
    expect(none.getAttribute('data-code')).toBe('None')
    expect(none.getAttribute('aria-label')).toBe('无')
  })

  it('方向键在选项间漫游并选中', async () => {
    const onChange = vi.fn()
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={onChange} ariaLabel="线型" />,
    )
    await openLineStyle()
    const group = document.querySelector('[role="radiogroup"]')!
    await act(async () => {
      group.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }),
      )
    })
    expect(onChange).toHaveBeenCalledWith('--')
  })

  it('方向键漫游不收起弹层；点选（click / Enter）才收起，焦点回到触发器', async () => {
    const onChange = vi.fn()
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={onChange} ariaLabel="线型" />,
    )
    await openLineStyle()
    const group = () => document.querySelector('[role="radiogroup"][aria-label="线型"]')
    await act(async () => {
      group()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    })
    // 漫游即选中（radiogroup 契约），但弹层还开着——连续按方向键要能继续走
    expect(onChange).toHaveBeenCalledWith('--')
    expect(group()).toBeTruthy()
    await act(async () => {
      radioByLabel('点线')!.click()
    })
    expect(onChange).toHaveBeenLastCalledWith(':')
    // 点选之后弹层收起
    expect(group()).toBeNull()
  })
})

describe('MarkerPicker', () => {
  it('触发器显示当前 marker 的名字；打开后是图形网格', async () => {
    const onChange = vi.fn()
    await mount(
      <MarkerPicker value="o" options={['None', 'o', 's', 'D', '^']} onChange={onChange} ariaLabel="标记" />,
    )
    const trigger = host.querySelector('button[aria-label="标记"]') as HTMLButtonElement
    expect(trigger.textContent).toContain('圆点')
    await act(async () => {
      trigger.click()
    })
    const diamond = radioByLabel('菱形')!
    expect(diamond.querySelector('svg')).toBeTruthy()
    await act(async () => {
      diamond.click()
    })
    expect(onChange).toHaveBeenCalledWith('D')
  })

  it('未识别 marker 显示原始代码，不丢失', async () => {
    await mount(
      <MarkerPicker value={'$\\odot$'} options={['None', 'o']} onChange={() => {}} ariaLabel="标记" />,
    )
    const trigger = host.querySelector('button[aria-label="标记"]') as HTMLButtonElement
    expect(trigger.textContent).toContain('$\\odot$')
  })
})

/* ------------------- MarkerPicker：引擎发来的「真实形状」 ------------------- */

const trig = () => host.querySelector('button[aria-label="标记"]') as HTMLButtonElement

/** 一个闭合三角（单位框 [-0.5, 0.5]，y 向上；末尾那个是 CLOSEPOLY 占位点） */
const TRIANGLE: MarkerShape = {
  kind: 'path',
  vertices: [
    [0, 0.5],
    [0.5, -0.5],
    [-0.5, -0.5],
    [0, 0],
  ],
  codes: [1, 2, 2, 79],
}

/** codes 为 null = 「首点 MOVETO，其余 LINETO」，不是「没有路径」 */
const DIAGONAL: MarkerShape = {
  kind: 'path',
  vertices: [
    [-0.5, -0.5],
    [0.5, 0.5],
  ],
  codes: null,
}

describe('MarkerPicker：脚本原始也画得出真实形状', () => {
  it('值 = original 且引擎认出名字：画那个图形，继承状态点仍在', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original', 'o', 's']}
        current={{ kind: 'named', name: 'o' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    // 形状与状态点是**并列**的两件事：形状说图上是个圆，状态点说这是继承来的
    expect(trig().querySelector('[data-marker-preview] circle')).toBeTruthy()
    expect(trig().querySelector('[data-marker-inherited]')).toBeTruthy()
    // 文字名把形状也说出来（网格里那一格的可达名与 tooltip 同一份）
    expect(trig().textContent).toContain('脚本原始')
    expect(trig().textContent).toContain('圆点')
  })

  it('引擎只给几何时照顶点画，路径码逐个翻成 SVG 指令', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original', 'o']}
        current={TRIANGLE}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    const d = trig().querySelector('[data-marker-preview] path')!.getAttribute('d')!
    // y 要翻过来：引擎的 y 向上，SVG 的 y 向下 —— 顶点 (0, 0.5) 必须落在**上**边
    expect(d.startsWith('M6.00 1.80')).toBe(true)
    expect(d).toContain('L10.20 10.20')
    expect(d).toContain('L1.80 10.20')
    expect(d.endsWith('Z')).toBe(true)
    // 同时填充与描边：开放子路径与来回穿过中心的闭合路径填出来都是零面积
    const path = trig().querySelector('[data-marker-preview] path')!
    expect(path.getAttribute('fill')).toBe('currentColor')
    expect(path.getAttribute('stroke')).toBe('currentColor')
    expect(trig().querySelector('[data-marker-inherited]')).toBeTruthy()
  })

  it('codes 为 null = 首点 MOVETO 其余 LINETO，不是「没有路径」', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original']}
        current={DIAGONAL}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    expect(trig().querySelector('[data-marker-preview] path')!.getAttribute('d')).toBe(
      'M1.80 10.20 L10.20 1.80',
    )
  })

  it('多个形状：不画其中任何一个，文字说「多个形状」', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original', 'o']}
        current={{ kind: 'multiple' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    expect(trig().querySelector('[data-marker-preview]')).toBeNull()
    expect(trig().querySelector('[data-marker-inherited]')).toBeTruthy()
    expect(trig().textContent).toContain('多个形状')
  })

  it('引擎没发事实（老引擎）：退回只有继承状态点，一个字节不变', async () => {
    await mount(
      <MarkerPicker value="original" options={['original', 'o']} onChange={() => {}} ariaLabel="标记" />,
    )
    expect(trig().querySelector('[data-marker-preview]')).toBeNull()
    expect(trig().querySelector('[data-marker-inherited]')).toBeTruthy()
    expect(trig().textContent).toContain('脚本原始')
  })

  it('too_complex / none 都不画形状：没有「那一个形状」可画', async () => {
    const cases: MarkerShape[] = [{ kind: 'too_complex' }, { kind: 'none' }]
    for (const current of cases) {
      await mount(
        <MarkerPicker
          value="original"
          options={['original']}
          current={current}
          onChange={() => {}}
          ariaLabel="标记"
        />,
      )
      expect(trig().querySelector('[data-marker-preview]')).toBeNull()
      await act(async () => {
        root?.unmount()
      })
      root = null
      document.body.innerHTML = ''
    }
  })

  it('引擎给了这边画不出的名字：退回代码字样，不画错一个形状', async () => {
    await mount(
      <MarkerPicker
        value={'$\\odot$'}
        options={['None', 'o']}
        current={{ kind: 'named', name: 'H' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    expect(trig().querySelector('[data-marker-preview]')).toBeNull()
    expect(trig().textContent).toContain('$\\odot$')
  })

  it('认不出的取值 + 几何：画形状，代码仍在文字里（不丢失）', async () => {
    await mount(
      <MarkerPicker
        value="(5, 1, 0)"
        options={['None', 'o']}
        current={TRIANGLE}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    expect(trig().querySelector('[data-marker-preview] path')).toBeTruthy()
    expect(trig().textContent).toContain('(5, 1, 0)')
  })

  it('事实只描述当前值那一格：别的格子照旧', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original', 'o', 's']}
        current={TRIANGLE}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await act(async () => {
      trig().click()
    })
    // 当前那一格（脚本原始）画的是引擎发来的三角
    const cur = radios().find((r) => r.getAttribute('aria-checked') === 'true')!
    expect(cur.querySelector('[data-marker-preview] path')!.getAttribute('d')).toContain(
      'M6.00 1.80',
    )
    // 方块那一格仍是方块，没被事实污染
    expect(radioByLabel('方块')!.querySelector('[data-marker-preview] rect')).toBeTruthy()
  })

  it('取值自己就是已知图形时不补那半句（「圆点（圆点）」是噪音）', async () => {
    await mount(
      <MarkerPicker
        value="o"
        options={['None', 'o']}
        current={{ kind: 'named', name: 'o' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    expect(trig().textContent).toBe('圆点')
  })
})

describe('HatchPicker', () => {
  it('空串是「无」，known 纹理有缩略图，点击写原始串', async () => {
    const onChange = vi.fn()
    await mount(
      <HatchPicker value="" options={['', '/', 'xx', '..']} onChange={onChange} ariaLabel="纹理" />,
    )
    const trigger = host.querySelector('button[aria-label="纹理"]') as HTMLButtonElement
    expect(trigger.textContent).toContain('无')
    await act(async () => {
      trigger.click()
    })
    const xx = radioByLabel('密交叉')!
    expect(xx.querySelector('svg pattern')).toBeTruthy()
    await act(async () => {
      xx.click()
    })
    expect(onChange).toHaveBeenCalledWith('xx')
  })

  /**
   * 审计 T21 的验收：**所有纹理选项有可理解的名称，图形与底层图案一一对应**。
   * 引擎的 `HATCHES` 是 20 个代码，逐个查——名字不许等于代码本身，也不许
   * 落到「纹理 <代码>」那条开集兜底上（那是给脚本自拼的花纹留的）。
   */
  it('引擎那 20 个纹理代码逐个有名字，名字里不出现代码', async () => {
    const HATCHES = ['', '/', '\\', '|', '-', '+', 'x', 'o', 'O', '.', '*', '//', '\\\\', 'xx', '..', '++',
      '///', '\\\\\\', 'xxx', '+++']
    const onChange = vi.fn()
    await mount(
      <HatchPicker value="" options={HATCHES} onChange={onChange} ariaLabel="纹理" />,
    )
    await act(async () => {
      ;(host.querySelector('button[aria-label="纹理"]') as HTMLButtonElement).click()
    })
    const names = radios().map((r) => r.getAttribute('aria-label')!)
    expect(names).toHaveLength(HATCHES.length)
    expect(new Set(names).size, '有两个纹理重名，图形与名字对不上').toBe(HATCHES.length)
    for (const [i, name] of names.entries()) {
      const code = HATCHES[i]
      expect(name, `${JSON.stringify(code)} 落到了开集兜底`).not.toContain('纹理 ')
      if (code) expect(name, `${JSON.stringify(code)} 的名字里带着代码`).not.toContain(code)
    }
  })
})

describe('ColormapPicker', () => {
  it('已知 cmap 的 stops 来自真实 matplotlib 采样', () => {
    expect(COLORMAP_STOPS.viridis[0]).toBe('#440154')
    expect(COLORMAP_STOPS.viridis.at(-1)).toBe('#fde725')
    for (const stops of Object.values(COLORMAP_STOPS)) expect(stops).toHaveLength(9)
    expect(colormapGradient('viridis')).toContain('linear-gradient')
    expect(colormapGradient('my_custom_cmap')).toBeNull()
  })

  it('触发器带渐变条；自定义 cmap 回落到名称', async () => {
    const onChange = vi.fn()
    await mount(
      <ColormapPicker value="viridis" options={['viridis', 'plasma']} onChange={onChange} ariaLabel="色图" />,
    )
    const trigger = host.querySelector('button[aria-label="色图"]') as HTMLButtonElement
    expect(trigger.textContent).toContain('viridis')
    await act(async () => {
      trigger.click()
    })
    await act(async () => {
      radios().find((r) => r.getAttribute('aria-label') === 'plasma')!.click()
    })
    expect(onChange).toHaveBeenCalledWith('plasma')
  })
})

describe('LegendPositionPicker', () => {
  const LOCS = [
    'best', 'upper right', 'upper left', 'lower left', 'lower right',
    'right', 'center left', 'center right', 'lower center', 'upper center', 'center',
  ]

  it('3×3 网格 + 「最佳位置」第十格；点击写 matplotlib loc 名', async () => {
    const onChange = vi.fn()
    await mount(
      <LegendPositionPicker value="lower right" options={LOCS} onChange={onChange} ariaLabel="位置" />,
    )
    expect(radioByLabel('右下')?.getAttribute('aria-checked')).toBe('true')
    await act(async () => {
      radioByLabel('左上')!.click()
    })
    expect(onChange).toHaveBeenCalledWith('upper left')
    // 2026-09-15 打磨：它是这一组的第十格；2026-12-24 起与属性栏其他控件同高（28），不再是 32px 方块。
    // **名字仍是「最佳位置」**（ADR 0034：`best` 是按数据避让，不是无上下文的
    // 「自动」）——同组那九格连可见文字都没有，可达名是唯一那一份；按钮上
    // 那两个字只是短写。两条一起断言，少一条都能被「把可达名也
    // 改成自动」这条变异绕过去
    const best = radioByLabel('最佳位置')!
    expect(best.className).toContain('h-7')
    expect(best.className).toContain('px-2.5')
    expect(best.textContent).toBe('自动')
    await act(async () => {
      best.click()
    })
    expect(onChange).toHaveBeenCalledWith('best')
  })

  it('manifest 没给的档位不渲染；custom 不显示假档位、也不另摆说明', async () => {
    await mount(
      <LegendPositionPicker
        value="custom"
        options={['custom', 'upper right', 'best']}
        onChange={() => {}}
        ariaLabel="位置"
      />,
    )
    expect(radioByLabel('左上')).toBeUndefined()
    expect(radioByLabel('右上')).toBeTruthy()
    expect(host.querySelector('p')).toBeNull()
  })

  // ------------------------------------------------------------------
  // 外侧锚点（ADR 0034 的 2026-09-07 修订）
  // ------------------------------------------------------------------
  it('引擎没宣称锚点能力时整个外侧带不出现——不给一个点了没反应的控件', async () => {
    await mount(
      <LegendPositionPicker value="best" options={LOCS} onChange={() => {}} ariaLabel="位置" />,
    )
    expect(radioByLabel('右侧上')).toBeUndefined()
    expect(host.querySelector('svg[role="img"]')).toBeNull()
  })

  it('外侧预设一次写下 loc + 锚点（两条是同一件事，不是两次修改）', async () => {
    const onPlace = vi.fn()
    await mount(
      <LegendPositionPicker
        value="best"
        options={LOCS}
        onChange={() => {}}
        onPlace={onPlace}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    await act(async () => {
      radioByLabel('右侧上')!.click()
    })
    expect(onPlace).toHaveBeenCalledWith({ loc: 'upper left', anchor: [1.02, 1] })
  })

  it('图内的一次点击把锚点清成 null——否则点了九宫格图例还在外面', async () => {
    const onPlace = vi.fn()
    await mount(
      <LegendPositionPicker
        value="upper left"
        options={LOCS}
        onChange={() => {}}
        onPlace={onPlace}
        anchor={[1.02, 1]}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    // 摆在外侧时九宫格一个都不标选中：那个 loc 说的是「贴锚点的哪个角」
    expect(radioByLabel('左上')?.getAttribute('aria-checked')).toBe('false')
    expect(radioByLabel('右侧上')?.getAttribute('aria-checked')).toBe('true')
    await act(async () => {
      radioByLabel('右下')!.click()
    })
    expect(onPlace).toHaveBeenCalledWith({ loc: 'lower right', anchor: null })
  })

  it('「最佳位置」也是图内一档：选它同样清掉锚点', async () => {
    const onPlace = vi.fn()
    await mount(
      <LegendPositionPicker
        value="upper left"
        options={LOCS}
        onChange={() => {}}
        onPlace={onPlace}
        anchor={[1.02, 1]}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    const best = radioByLabel('最佳位置')!
    await act(async () => {
      best.click()
    })
    expect(onPlace).toHaveBeenCalledWith({ loc: 'best', anchor: null })
  })

  it('自定义锚点：改 x 只动 x，loc 原样带过去', async () => {
    const onPlace = vi.fn()
    await mount(
      <LegendPositionPicker
        value="center left"
        options={LOCS}
        onChange={() => {}}
        onPlace={onPlace}
        anchor={[1.02, 0.5]}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    const x = document.querySelector<HTMLInputElement>('input[aria-label="锚点 x（容器分数）"]')!
    await act(async () => {
      x.focus()
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(x, '1.2')
      x.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => {
      x.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(onPlace).toHaveBeenCalledWith({ loc: 'center left', anchor: [1.2, 0.5] })
  })

  it('内侧不出现锚点输入框', async () => {
    await mount(
      <LegendPositionPicker
        value="upper left"
        options={LOCS}
        onChange={() => {}}
        onPlace={() => {}}
        anchor={null}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    expect(document.querySelector('input[aria-label="锚点 x（容器分数）"]')).toBeNull()
  })

  it('示意图按当前值重画：内侧的方块在容器里，外侧的在容器右边', async () => {
    const chipX = async (anchor: [number, number] | null) => {
      await mount(
        <LegendPositionPicker
          value="upper left"
          options={LOCS}
          onChange={() => {}}
          onPlace={() => {}}
          anchor={anchor}
          anchorSupported
          ariaLabel="位置"
        />,
      )
      const svg = host.querySelector('svg[role="img"]')!
      const rects = Array.from(svg.querySelectorAll('rect'))
      // 第一个 rect 是容器边界，第二个（有的话）是图例
      const chip = rects[1]
      const x = chip ? Number(chip.getAttribute('x')) : null
      await act(async () => {
        root?.unmount()
      })
      document.body.innerHTML = ''
      return { x, boxRight: Number(rects[0].getAttribute('x')) + Number(rects[0].getAttribute('width')) }
    }
    const inside = await chipX(null)
    const outside = await chipX([1.02, 1])
    expect(inside.x).toBeLessThan(inside.boxRight)
    expect(outside.x).toBeGreaterThanOrEqual(outside.boxRight)
  })

  it('多选取值不一致（value=null）时不画一个猜的方块，也不标任何外侧位', async () => {
    await mount(
      <LegendPositionPicker
        value={null}
        options={LOCS}
        onChange={() => {}}
        onPlace={() => {}}
        anchor={null}
        anchorSupported
        ariaLabel="位置"
      />,
    )
    const svg = host.querySelector('svg[role="img"]')!
    expect(svg.querySelectorAll('rect')).toHaveLength(1)
    expect(radios().filter((r) => r.getAttribute('aria-checked') === 'true')).toHaveLength(0)
  })
})

describe('ArrowPickers', () => {
  it('arrowstyle：已知样式有箭头预览，custom 显示原文', async () => {
    const onChange = vi.fn()
    await mount(
      <ArrowStylePicker
        value="->"
        options={['-', '->', '-|>', 'custom']}
        onChange={onChange}
        ariaLabel="箭头样式"
      />,
    )
    expect(radioByLabel('细箭头')?.getAttribute('aria-checked')).toBe('true')
    await act(async () => {
      radioByLabel('实心箭头')!.click()
    })
    expect(onChange).toHaveBeenCalledWith('-|>')
  })

  it('画布端型：四档各有预览，选中写 ArrowHeadType', async () => {
    const onChange = vi.fn()
    await mount(
      <ArrowHeadPicker value="triangle" at="end" onChange={onChange} ariaLabel="终点端型" />,
    )
    expect(radios()).toHaveLength(4)
    await act(async () => {
      radioByLabel('短线')!.click()
    })
    expect(onChange).toHaveBeenCalledWith('bar')
  })
})

describe('TickAndSpineDiagram', () => {
  const adapterOf = (over: Partial<TickSpineAdapter> = {}, state: Record<string, boolean> = {}) => {
    const values: Record<string, boolean> = {
      ticks_bottom: true, ticks_top: false, ticks_left: true, ticks_right: false,
      spine_bottom: true, spine_top: true, spine_left: true, spine_right: true,
      grid_x: false, grid_y: false,
      ...state,
    }
    return {
      has: (p: string) => p in values,
      read: (p: string) => values[p],
      toggle: vi.fn(),
      labelOf: (p: string) => `L:${p}`,
      isOverridden: () => false,
      resetAll: vi.fn(),
      ...over,
    } satisfies TickSpineAdapter
  }

  const sw = (label: string) =>
    Array.from(document.querySelectorAll<HTMLElement>('[role="switch"]')).find(
      (el) => el.getAttribute('aria-label') === label,
    )

  it('每条边单独成 switch，aria-checked 反映实况，点击取反', async () => {
    const a = adapterOf()
    await mount(<TickAndSpineDiagram adapter={a} />)
    const top = sw('L:ticks_top')!
    expect(top.getAttribute('aria-checked')).toBe('false')
    await act(async () => {
      top.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(a.toggle).toHaveBeenCalledWith('ticks_top', true)
  })

  it('键盘 Enter 同样切换；每条边可聚焦', async () => {
    const a = adapterOf()
    await mount(<TickAndSpineDiagram adapter={a} />)
    const left = sw('L:spine_left')!
    expect(left.getAttribute('tabindex')).toBe('0')
    await act(async () => {
      left.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(a.toggle).toHaveBeenCalledWith('spine_left', false)
  })

  it('manifest 没有的字段整块不画；全缺时组件不渲染', async () => {
    const a = adapterOf({ has: (p) => p.startsWith('ticks_') })
    await mount(<TickAndSpineDiagram adapter={a} />)
    expect(sw('L:ticks_bottom')).toBeTruthy()
    expect(sw('L:spine_bottom')).toBeUndefined()

    await act(async () => {
      root!.unmount()
    })
    document.body.innerHTML = ''
    const none = adapterOf({ has: () => false })
    await mount(<TickAndSpineDiagram adapter={none} />)
    expect(document.querySelectorAll('[role="switch"]')).toHaveLength(0)
  })

  it('已修改的边在图上自己标出；恢复只有一个动作（不再逐边出 chip）', async () => {
    const a = adapterOf({ isOverridden: (p: string) => p === 'ticks_top' })
    await mount(<TickAndSpineDiagram adapter={a} />)
    // 修改标记跟着那条边走：只有上边带 data-tick-modified
    expect(sw('L:ticks_top')?.getAttribute('data-tick-modified')).toBe('true')
    expect(sw('L:ticks_bottom')?.getAttribute('data-tick-modified')).toBeNull()
    // 以前这里长出一排「上边刻度线 ×」chip——与图上的状态重复表达同一组设置
    expect(
      Array.from(host.querySelectorAll('button')).some((b) =>
        b.getAttribute('aria-label')?.includes('L:ticks_top'),
      ),
    ).toBe(false)
    const reset = host.querySelector('[data-tick-reset-all]') as HTMLButtonElement
    expect(reset).toBeTruthy()
    await act(async () => {
      reset.click()
    })
    expect(a.resetAll).toHaveBeenCalledTimes(1)
  })

  it('什么都没改过时没有恢复按钮', async () => {
    await mount(<TickAndSpineDiagram adapter={adapterOf()} />)
    expect(host.querySelector('[data-tick-reset-all]')).toBeNull()
  })
})

describe('OptionGrid：内部代码不进可见文案（审计 T15 / T21）', () => {
  it('tooltip 只说名字，代码落成 data-code', async () => {
    expect(tipLabelOf({ label: '无', code: 'None' })).toBe('无')
    expect(tipLabelOf({ label: '点线', code: ':' })).toBe('点线')
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={() => {}} ariaLabel="线型" />,
    )
    await openLineStyle()
    const dotted = radioByLabel('点线')!
    expect(dotted.getAttribute('data-code')).toBe(':')
    expect(dotted.getAttribute('aria-label')).toBe('点线')
  })

  /**
   * **气泡关着的时候整条判据是恒真的**——Radix 的 Content 只在打开时才进
   * DOM，所以「页面里没有 `名字 · 代码`」在任何实现下都成立。要判它就得先
   * 把气泡打开（聚焦触发器），再看气泡里那句话。
   *
   * 量的是**网格形态**的选择器（填充纹理）：它的格子只有图形，气泡是唯一
   * 说得出名字的地方。单列形态（线型 / 端型 / 箭头样式）自己印了名字，
   * 2026-09-15 打磨 E12 起不再包 Tip——见下一条。
   */
  it('聚焦弹出的气泡里只有名字，没有 “斜线 · /” 这种拼法', async () => {
    await mount(<HatchPicker value="/" options={['', '/', '\\\\']} onChange={() => {}} ariaLabel="填充纹理" />)
    await openLineStyle('填充纹理')
    const cell = radios().find((r) => r.getAttribute('data-code') === '/')!
    const name = cell.getAttribute('aria-label')!
    await act(async () => {
      cell.focus()
      cell.dispatchEvent(new FocusEvent('focus', { bubbles: false }))
      cell.dispatchEvent(new FocusEvent('focusin', { bubbles: true }))
    })
    const tip = document.querySelector('[role="tooltip"]')
    expect(tip, '气泡没打开，这条判据就是恒真的').toBeTruthy()
    expect(tip!.textContent).toBe(name)
  })

  /**
   * 打磨 E12：单列样张的行里已经印着「实线」两个字，再挂一枚写着「实线」的气泡
   * 就是把同一句话盖在它自己上面。可达名仍在 `aria-label` 上，读屏不受影响。
   *
   * 判据分两半，缺一半就恒真：① 名字确实印在行里（不是把名字一起弄丢了）；
   * ② 聚焦之后没有气泡（用与上一条**同一套**聚焦事件——换一套的话「没气泡」
   * 可能只是因为这一套触发不了 Radix）。
   */
  it('单列样张自己印了名字，就不再包气泡（不把同一句话说两遍）', async () => {
    await mount(
      <LineStylePicker value="-" options={['-', '--', ':', '-.']} onChange={() => {}} ariaLabel="线型" />,
    )
    await openLineStyle()
    const dotted = radioByLabel('点线')!
    expect(dotted.textContent).toContain('点线')
    await act(async () => {
      dotted.focus()
      dotted.dispatchEvent(new FocusEvent('focus', { bubbles: false }))
      dotted.dispatchEvent(new FocusEvent('focusin', { bubbles: true }))
    })
    expect(document.querySelector('[role="tooltip"]')).toBeNull()
  })
})

/* ---------- MarkerPicker：override 之后「脚本原始」那一格画的是原样 ---------- */

/**
 * 换过标记之后 `marker_current` 读的是图上此刻那条路径，脚本原来那条已经不在
 * 图上——「脚本原始」那一格于是只剩一个空的继承状态点，用户看不出点下去会
 * 变成什么。`marker_original` 补的正是那句话。
 *
 * 钉的是坏掉之后会怎样：
 *
 * * 那一格改画当前形状 → 界面言之凿凿地承诺「回到这里会变成三角」，点下去
 *   却回到了圆；
 * * 原样漏到别的格子 → 方块那一格画成了圆；
 * * 引擎没发原样时不退回 `current` → 没改过的散点那一格又空了（本轮之前的
 *   样子），漂移的代价从「回到原状」变成「比原状更差」。
 */
const cellOf = (v: string) => document.querySelector<HTMLElement>(`[data-value="${v}"]`)!

async function openGrid() {
  await act(async () => {
    trig().click()
  })
}

describe('MarkerPicker：override 之后仍看得见脚本原来那个形状', () => {
  it('换成三角之后，「脚本原始」那一格画的是原来那个圆，不是三角', async () => {
    await mount(
      <MarkerPicker
        value="^"
        options={['original', 'o', 's', '^']}
        current={{ kind: 'named', name: '^' }}
        original={{ kind: 'named', name: 'o' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await openGrid()
    const orig = cellOf('original')
    // 画的是圆（原样），不是三角（当前）——两者在 SVG 里是不同的标签
    expect(orig.querySelector('[data-marker-preview] circle')).toBeTruthy()
    expect(orig.querySelector('[data-marker-preview] path')).toBeNull()
    // 「这一格是继承」没有因此消失：形状说会变成圆，状态点说那是脚本给的
    expect(orig.querySelector('[data-marker-inherited]')).toBeTruthy()
    // 文字名也把形状说出来（图形之外必须有文字名）
    expect(orig.getAttribute('aria-label')).toContain('脚本原始')
    expect(orig.getAttribute('aria-label')).toContain('圆点')
    // 选中的那一格仍画它自己的三角，触发按钮同理
    expect(cellOf('^').querySelector('[data-marker-preview] path')).toBeTruthy()
    expect(trig().querySelector('[data-marker-preview] circle')).toBeNull()
  })

  it('原样只喂给「脚本原始」那一格：别的格子照旧画它们自己的取值', async () => {
    await mount(
      <MarkerPicker
        value="^"
        options={['original', 'o', 's', '^']}
        current={{ kind: 'named', name: '^' }}
        original={{ kind: 'named', name: 'o' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await openGrid()
    expect(cellOf('s').querySelector('[data-marker-preview] rect')).toBeTruthy()
    expect(cellOf('s').querySelector('[data-marker-preview] circle')).toBeNull()
  })

  it('原样是几何：照顶点画，y 仍要翻过来', async () => {
    await mount(
      <MarkerPicker
        value="o"
        options={['original', 'o']}
        current={{ kind: 'named', name: 'o' }}
        original={TRIANGLE}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await openGrid()
    const d = cellOf('original').querySelector('[data-marker-preview] path')!.getAttribute('d')!
    expect(d.startsWith('M6.00 1.80')).toBe(true)
  })

  it('引擎没发原样、当前值就是脚本原始：那一格退回按 current 画（现有行为）', async () => {
    await mount(
      <MarkerPicker
        value="original"
        options={['original', 'o', 's']}
        current={{ kind: 'named', name: 'o' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await openGrid()
    expect(cellOf('original').querySelector('[data-marker-preview] circle')).toBeTruthy()
    expect(trig().querySelector('[data-marker-preview] circle')).toBeTruthy()
  })

  it('引擎没发原样、当前值是别的（老引擎）：那一格退回只剩继承状态点，不谎报当前形状', async () => {
    await mount(
      <MarkerPicker
        value="^"
        options={['original', 'o', '^']}
        current={{ kind: 'named', name: '^' }}
        onChange={() => {}}
        ariaLabel="标记"
      />,
    )
    await openGrid()
    const orig = cellOf('original')
    expect(orig.querySelector('[data-marker-preview]')).toBeNull()
    expect(orig.querySelector('[data-marker-inherited]')).toBeTruthy()
  })
})
