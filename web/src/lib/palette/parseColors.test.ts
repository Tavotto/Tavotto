import { describe, expect, it } from 'vitest'
import { MAX_COLORS } from './colormapValue'
import { parseColorFile, parseColors } from './parseColors'

const three = ['#1b9e77', '#d95f02', '#7570b3']
const colors = (text: string, file?: string) => parseColors(text, file)?.colors

describe('粘贴的配色', () => {
  it.each([
    ['逗号分隔', '#1B9E77, #D95F02, #7570B3'],
    ['R 向量', 'cols <- c("#1B9E77", "#D95F02", "#7570B3")'],
    ['Python 列表', "colors = ['#1B9E77', '#D95F02', '#7570B3']"],
    ['带透明度的八位', '#1B9E77FF #D95F02FF #7570B3FF'],
    ['不带井号', '1B9E77 D95F02 7570B3'],
    ['JSON 数组、不带井号', '["1B9E77","D95F02","7570B3"]'],
    ['rgb()', 'rgb(27,158,119) rgb(217, 95, 2) rgba(117,112,179,.5)'],
    ['0–255 数字表', '27 158 119\n217 95 2\n117 112 179'],
    ['带表头的 csv', 'r,g,b\n27,158,119\n217,95,2\n117,112,179'],
    ['元组', '[(27, 158, 119), (217, 95, 2), (117, 112, 179)]'],
    ['GIMP', 'GIMP Palette\nName: Dark\n#\n 27 158 119\tgreen\n217  95   2\torange\n117 112 179\tviolet'],
    ['CRLF', '#1B9E77\r\n#D95F02\r\n#7570B3\r\n'],
  ])('%s', (_n, text) => expect(colors(text)).toEqual(three))

  it('三位色号展开', () => expect(colors('#abc #000')).toEqual(['#aabbcc', '#000000']))
  it('0–1 还是 0–255 由整份定：0–255 表里的 (0, 1, 1) 不是青色', () => {
    expect(colors('0 1 1\n255 255 255')).toEqual(['#000101', '#ffffff'])
    expect(colors('0 1 1\n1 1 1')).toEqual(['#00ffff', '#ffffff'])
  })
  it.each(['', 'hello', '1 2', '1 2 3\nabc def ghi', '300 0 0\n0 0 0', '{"a": 1}', '-1 0 0\n1 1 1'])('认不出就是 null：%j', (t) =>
    expect(parseColors(t)).toBeNull(),
  )
})

describe('带位置的色表', () => {
  it('ParaView：颜色恒为 0–1，名字带进来；等距的原样', () => {
    const doc = [{ Name: 'Lab', RGBPoints: [0, 0, 0, 0, 0.5, 1, 0, 0, 1, 1, 1, 1] }]
    expect(parseColors(JSON.stringify(doc))).toEqual({ colors: ['#000000', '#ff0000', '#ffffff'], name: 'Lab' })
  })
  it('不等距的重采样：中点不落在正中', () => {
    const got = colors(JSON.stringify([[0, '#000000'], [0.25, '#ffffff'], [1, '#ffffff']]))!
    expect(got).toHaveLength(MAX_COLORS)
    expect(got[0]).toBe('#000000')
    expect(parseInt(got[32].slice(1, 3), 16)).toBeGreaterThan(120)
    expect(got[70]).toBe('#ffffff')
  })
  it('.cpt：连续的并掉重复端点，分段的标成分段', () => {
    expect(parseColors('# c\n0 0 0 0 1 255 0 0\n1 255 0 0 2 255 255 255\nB 0 0 0\nF 255 255 255\nN 128 128 128', 'a.cpt')).toEqual({
      colors: ['#000000', '#ff0000', '#ffffff'],
    })
    expect(parseColors('0 27/158/119 1 27/158/119\n1 217/95/2 2 217/95/2', 'a.cpt')).toEqual({ colors: three.slice(0, 2), discrete: true })
  })
  it('.cpt 分段不等宽：按宽度铺成等宽的格，分界不挪位', () => {
    const got = parseColors('0 255 0 0 1 255 0 0\n1 0 0 255 100 0 0 255', 'a.cpt')!
    expect(got.discrete).toBe(true)
    expect(got.colors).toEqual(['#ff0000', ...Array(99).fill('#0000ff')])
    // 上限内对不齐：按上限取，分界仍在原来的比例上
    const odd = colors('0 255 0 0 1 255 0 0\n1 0 0 255 1000 0 0 255', 'a.cpt')!
    expect(odd).toHaveLength(MAX_COLORS)
  })
  it('四列：红通道递增的 RGBA 不当成位置', () => {
    expect(colors('[[0,0,1,1],[1,0,0,1]]')).toEqual(['#0000ff', '#ff0000'])
    expect(colors('0 0 255 255\n255 0 0 255')).toEqual(['#0000ff', '#ff0000'])
    // 末列不是清一色不透明 = 位置 + 颜色；表头写明位置的也是
    expect(colors('0 0 0 0\n1 255 0 0')).toEqual(['#000000', '#ff0000'])
    expect(colors('position,r,g,b\n0,0,1,1\n1,0,0,1')).toEqual(['#00ffff', '#0000ff'])
  })
  it('多于上限的重采样到上限，首尾不变', () => {
    const many = Array.from({ length: 1000 }, (_, i) => `${i % 256} ${i % 256} ${i % 256}`).join('\n')
    expect(colors(many)).toHaveLength(MAX_COLORS)
  })
})

describe('文件', () => {
  it('RIFF .pal；没有自带名字时用文件名', async () => {
    const head = [...'RIFF'].map((c) => c.charCodeAt(0)).concat([0, 0, 0, 0], [...'PAL data'].map((c) => c.charCodeAt(0)), [0, 0, 0, 0], [0, 3], [2, 0])
    const f = new File([new Uint8Array([...head, 27, 158, 119, 0, 217, 95, 2, 0])], 'lab colors.pal')
    expect(await parseColorFile(f)).toEqual({ colors: three.slice(0, 2), name: 'lab colors' })
  })
  it('自己导出的配色读得回来', async () => {
    const f = new File([JSON.stringify({ kind: 'palette', display_name: '实验室', data: { use: 'colormap', colors: three, discrete: true } })], 'x.json')
    expect(await parseColorFile(f)).toEqual({ colors: three, name: '实验室', discrete: true })
  })
})
