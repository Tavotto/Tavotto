import { createHash } from 'node:crypto'
import { copyFileSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Locator } from '@playwright/test'
import type { ChartBinding } from '../src/types/chartModel'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { chooseOriginFile, saveOriginCopy } from './origin'

// Playwright fill() can fire thousands of input events for a long TSV in Chromium.
// Only type into one cell if that reproduces the entire expected table.
function singleCellEdit(before: string, after: string) {
  const fields = before.split(/[\t\n]/)
  const updated = after.split(/[\t\n]/)
  if (fields.length !== updated.length) return
  const i = fields.findIndex((field, index) => field !== updated[index])
  if (i < 0 || !updated[i]) return
  const start = fields.slice(0, i).reduce((offset, field) => offset + field.length + 1, 0)
  const end = start + fields[i].length
  if (before.slice(0, start) + updated[i] + before.slice(end) === after) {
    return { start, end, value: updated[i] }
  }
}

// 每个样例都用独立的项目和进程，按样例分片，避免整组集中在同一台 CI 机器上。
// 同一台机器仍按 playwright.config.ts 的 workers 设置运行。
test.describe.configure({ mode: 'parallel' })

for (const sample of [
  {
    file: 'originlab/TerDensity', field: 'data-chart-data', title: 'a ternary component driving both position and density',
    cell: { column: 'Book1_A', row: 0, value: 0.25, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/CorrChord', field: 'data-chart-data', title: 'the width at one end of a paired chord',
    cell: { column: 'Book613_D@3', row: 1, value: 2, linkedColumns: ['Book613_D@3'] },
  },
  {
    file: 'originlab/PeriodicTable', field: 'data-chart-data', title: 'a periodic table cell bound to position, colour and label',
    cell: { column: 'Book1_E', row: 0, value: 2000, linkedColumns: ['Book1_E'] },
  },
  {
    file: 'originlab/CorrelationNetwork', field: 'data-chart-data', title: 'a node referenced by eight correlation links',
    cell: { column: 'ProteinConsum_E@2', row: 0, value: 0.35, linkedColumns: ['ProteinConsum_E@2'] },
  },
  {
    file: 'originlab/CorrelationNetwork', field: 'data-chart-data', title: 'a node name shared by incoming and outgoing network links',
    cell: { column: 'ProteinConsum_D@2', row: 3, value: '03', linkedColumns: ['ProteinConsum_D@2'] },
  },
  {
    file: 'originlab/CorrelationNetwork', field: 'data-chart-data', title: 'a weighted link redirected to its own network node',
    cell: { column: 'ProteinConsum_B@2', row: 0, value: 'Red Meat', linkedColumns: ['ProteinConsum_B@2'] },
  },
  { file: 'originlab/3DMap', graphPage: 'Image1', field: 'data-chart-grid-cell', title: 'two elevations of a native image window' },
  { file: 'originlab/3DMap', graphPage: 'Graph1', field: 'data-chart-grid-cell', title: 'two elevations bound to the mapped 3D surface' },
  { file: 'originlab/Climate', field: 'data-chart-grid-cell', title: 'a missing temperature and the last cell of a 360 by 720 matrix' },
  {
    file: 'originlab/3DHistogram', field: 'data-chart-grid', title: 'a count matrix and its original pair of observation columns',
  },
  {
    file: 'originlab/gcirbar', field: 'data-chart-data', title: 'the named worksheet row of a grouped circular bar',
    cell: { column: 'Book1_C@2', row: 21, value: 17, linkedColumns: ['Book1_C@2'] },
  },
  {
    file: 'originlab/Speedometer', field: 'data-chart-data', title: 'a radial pointer and its worksheet-linked dial reading',
    cell: { column: 'Book1_C@2', row: 0, value: 20, linkedColumns: ['Book1_C@2'] },
  },
  {
    file: 'originlab/CircularRadar', field: 'data-chart-data', title: 'worksheet spokes of a circular radar chart',
    cell: { column: 'Book1_A', row: 2, value: 'New spoke', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/CircularRadar', field: 'data-chart-data', title: 'an added worksheet row and sixth spoke of a circular radar chart',
    cell: { column: 'Book1_A', row: 5, value: '006', linkedColumns: ['Book1_A'] },
    otherCells: { Book1_B: 6.75, Book1_C: 7.5, Book1_D: 5.25 },
  },
  {
    file: 'originlab/CornerHist', field: 'data-chart-data', title: 'paired measurements feeding the rotated grouped histogram',
    cell: { column: 'Book1_A', row: 0, value: 2.2729083707116, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/CornerHist-stored-counts', field: 'data-chart-data', title: 'paired measurements replacing saved histogram counts',
    cell: { column: 'Book1_A', row: 0, value: 2.2729083707116, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/StackedBarMap', field: 'data-chart-data', title: 'map columns sized against the largest worksheet total',
    depthHeader: { column: 'Book1_E', field: 'label', before: 'C', after: 'Canopy', count: 3 },
    cell: { column: 'Book1_D', row: 0, value: 24, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/PStackedBarMap', graphPage: 'Graph1', field: 'data-chart-data', title: 'map columns normalized independently at each coordinate',
    depthHeader: { column: 'Book1_E', field: 'label', before: 'C', after: 'Canopy', count: 3 },
    cell: { column: 'Book1_D', row: 0, value: 24, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/DistBoxData', field: 'data-chart-data', title: 'two distribution layers sharing four worksheet columns',
    cell: { column: 'Book1_A', row: 0, value: 3.99, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/raincloud', field: 'data-chart-data', title: 'raincloud observations with linked dots, density and standard deviation',
    cell: { column: 'Book2_A', row: 0, value: 5.25, linkedColumns: ['Book2_A'] },
  },
  {
    file: 'originlab/ViolinSplitConf', field: 'data-chart-data', title: 'split violin observations linked to two worksheets and six native intervals',
    cell: { column: 'Book1_A@2', row: 0, value: 78, linkedColumns: ['Book1_A@2'] },
  },
  {
    file: 'originlab/gradSunburst', field: 'data-chart-data', title: 'inherited sunburst colors, a weighted sector and a regrouped month',
    cell: { column: 'Book1_D', row: 1, value: 70, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/csunburst', field: 'data-chart-data', title: 'a sunburst branch and its radial caption',
    cell: { column: 'Book1_A', row: 0, value: 'A2', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/PieCat', field: 'data-chart-data', title: 'pie sectors following a new worksheet category',
    cell: { column: 'Book1_A@3', row: 0, value: '010', linkedColumns: ['Book1_A@3'] },
  },
  {
    file: 'originlab/TriContourNoLine', field: 'data-chart-data', title: 'XYZ contours recalculated from their worksheet',
    cell: { column: 'Book1_A', row: 4996, value: 5.447, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/LogLog', field: 'data-chart-data', title: 'a missing X cell shared by three logarithmic curves',
    cell: { column: 'Book1_A', row: 24, value: '', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/multiBridge', field: 'data-chart-data', title: 'a cumulative bridge row moved to another panel',
    cell: { column: 'Book1_B@3', row: 2, value: 'G2', linkedColumns: ['Book1_B@3'] },
  },
  {
    file: 'originlab/clusterellipse', field: 'data-chart-data', title: 'group prediction ellipses following scatter observations',
    cell: { column: 'Book1_A', row: 0, value: -1.4, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/DistributionArea', field: 'data-chart-data', title: 'peak-normalized distributions bound to worksheet observations',
    cell: { column: 'Book125_A', row: 1, value: 17.4, linkedColumns: ['Book125_A'] },
  },
  {
    file: 'originlab/BeAfBar', markerGid: 'axes_2.lines_54', field: 'data-chart-data', title: 'paired scores and names across three panels',
    cell: { column: 'Book1_D@2', row: 0, value: 19, linkedColumns: ['Book1_D@2'] },
  },
  {
    file: 'originlab/BeAf2Ys', field: 'data-chart-data', title: 'paired observations on independent Y axes',
    cell: { column: 'Book1_B', row: 2, value: 0.42, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/2Ys_StackColLine', field: 'data-chart-data', title: 'a right-axis line on its own worksheet above patterned stacks',
    cell: { column: 'Book2_B@2', row: 1, value: 0.75, linkedColumns: ['Book2_B@2'] },
  },
  {
    file: 'originlab/EnergyDiagram', field: 'data-chart-data', title: 'energy level labels bound to their worksheet rows',
    cell: { column: 'Book1_D@2', row: 1, value: 'Intermediate', linkedColumns: ['Book1_D@2'] },
  },
  {
    file: 'originlab/RadialBub', field: 'data-chart-data', title: 'radial bubbles linked to spokes, rings and the source matrix',
    cell: { column: 'Book1_C@2', row: 0, value: 91, linkedColumns: ['Book1_C@2'] },
  },
  {
    file: 'originlab/MatrixBubble', field: 'data-chart-data', title: 'categorical bubbles sized and coloured by the worksheet',
    cell: { column: 'Book2_C@2', row: 0, value: 70, linkedColumns: ['Book2_C@2'] },
  },
  {
    file: 'originlab/ColormapLine', field: 'data-chart-data', title: 'line segments coloured from a third worksheet column',
    cell: { column: 'Book1_C', row: 100, value: 0.95, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'iris', field: 'data-chart-data', title: 'iris fit bounds identified by their worksheet names',
    cell: { column: 'Book2_I', row: 48, value: 2.5, linkedColumns: ['Book2_I'] },
  },
  {
    file: 'iris', field: 'data-chart-data', title: 'iris observations growing past the original scatter range',
    cell: { column: 'Book2_A', row: 50, value: 5.65, linkedColumns: ['Book2_A'] },
    otherCells: { Book2_B: 1.85 },
  },
  {
    file: 'fmri', field: 'data-chart-data', title: 'a time point shared by two means and both confidence bands',
    cell: { column: 'Book2_A', row: 19, value: 19, linkedColumns: ['Book2_A'] },
    otherCells: { Book2_B: -0.025, Book2_D: -0.045, Book2_E: -0.005, Book2_F: 0.035, Book2_H: 0.01, Book2_I: 0.06 },
  },
  {
    file: 'fmri', field: 'data-chart-data', title: 'a fractional time point on a formerly integer worksheet axis',
    cell: { column: 'Book2_A', row: 2, value: 2.375, linkedColumns: ['Book2_A'] },
    widenedColumn: 'Book2_A',
  },
  {
    file: 'tips', field: 'data-chart-data', title: 'numeric columns with attached errors',
    cell: { column: 'Book2_C', row: 0, value: 0.84, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'penguins_box', field: 'data-chart-data', title: 'box observations and a whisker beyond the original bin range',
    cell: { column: 'Book2_A', row: 0, value: 2501, linkedColumns: ['Book2_A'] },
  },
  {
    file: 'originlab/Delaunay', markerGid: 'axes_0.lines_0', field: 'data-chart-data', title: 'a Delaunay mesh following its editable XY observations',
    cell: { column: 'Book1_B', row: 44, value: 17.25, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/clusterscatters', markerGid: 'axes_0.lines_1', field: 'data-chart-data', title: 'scatter colours from numeric worksheet groups',
    cell: { column: 'Book1_C', row: 0, value: 3, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/gLineSymbol', field: 'data-chart-data', title: 'worksheet groups controlling lines, symbols and legend entries',
    cell: { column: 'Book1_C', row: 4, value: 'Extra group', linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/gLine', field: 'data-chart-data', title: 'worksheet groups controlling lines and legend entries',
    cell: { column: 'Book1_C', row: 4, value: 'Extra group', linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/PosNegBar', field: 'data-chart-data', title: 'signed columns following a changed worksheet value',
    cell: { column: 'Book1_B', row: 0, value: 1.65, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/g3DStackedBar', field: 'data-chart-data', title: 'a worksheet value under a grouped XYZ stack',
    depthHeader: { column: 'Book1_D', field: 'comment', before: 'A', after: 'B', count: 13 },
    cell: { column: 'Book1_C', row: 0, value: 137, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/2ZsXYZBars', field: 'data-chart-data', title: 'paired XYZ columns using independent depth scales',
    cell: { column: 'Book1_D', row: 0, value: 11000, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/GL3DFloatBar', field: 'data-chart-data', title: 'a floating XYZ column bound to both worksheet endpoints',
    depthHeader: { column: 'Book1_C', field: 'unit', before: '', after: 'kg', count: 6 },
    cell: { column: 'Book1_C', row: 0, value: 15, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/3Dgradbars', field: 'data-chart-data', title: 'a height-coloured XYZ column sharing two categorical axes',
    cell: { column: 'Book1_C', row: 0, value: 19.5, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/3DCylinder', field: 'data-chart-data', title: 'grouped cylinders following an edited categorical time point',
    cell: { column: 'Book2_A', row: 0, value: '90 min', linkedColumns: ['Book2_A'] },
  },
  {
    file: 'originlab/3DConLine', field: 'data-chart-data', title: 'connected cone tips sharing the edited worksheet height',
    depthHeader: { column: 'Book34_B', field: 'label', before: '', after: 'Group Label', count: 8 },
    cell: { column: 'Book34_B', row: 7, value: 6.3, linkedColumns: ['Book34_B'] },
  },
  {
    file: 'originlab/3DBar2Plane', graphPage: 'Graph1', field: 'data-chart-data', title: 'two projected bar series following their shared worksheet spacing',
    depthHeader: { column: 'Book1_B', field: 'comment', before: '', after: 'Measured bar', count: 8 },
    cell: { column: 'Book1_A', row: 6, value: 7.5, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/2YsWaterfall3D', field: 'data-chart-data', title: 'a right-ordinate waterfall cell and depth on the shared camera',
    depthHeader: { column: 'Book214_E', field: 'parameter', before: '1', after: '2.25', count: 8 },
    cell: { column: 'Book214_E', row: 1, value: 17.4, linkedColumns: ['Book214_E'] },
  },
  {
    file: 'originlab/3DXRD', field: 'data-chart-data', title: 'a projected band end with linked worksheet caption and group ink',
    cell: { column: 'Book1_B', row: 448, value: 36, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/glStackedLineSymb', field: 'data-chart-data', title: 'a 3D error bar and its worksheet depth',
    depthHeader: { column: 'Book1_B', field: 'comment', before: '100', after: '250', count: 12 },
    cell: { column: 'Book1_C', row: 5, value: 150, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/waterfallcolorfill', field: 'data-chart-data', title: 'a colormapped waterfall peak with a shared colour scale',
    depthHeader: { column: 'Book1_C', field: 'label', before: '602', after: '603', count: 6 },
    cell: { column: 'Book1_C', row: 250, value: 940, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/waterfallinset', field: 'data-chart-data', title: 'a worksheet peak on its depth plane with an independent inset',
    depthHeader: { column: 'Book1_C', field: 'label', before: '0.01', after: '0.030', count: 13 },
    cell: { column: 'Book1_C', row: 1100, value: 48000, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/OffsetStackArea', field: 'data-chart-data', title: 'filled spectra moving together after a worksheet peak edit',
    cell: { column: 'Book3_C', row: 15, value: 180, linkedColumns: ['Book3_C'] },
  },
  {
    file: 'originlab/gStackedLines', field: 'data-chart-data', title: 'stacked spectra moving after a peak edit',
    cell: { column: 'Book1_B', row: 270, value: 1470.37, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/BoxNWidth', field: 'data-chart-data', title: 'sample-size boxes in an embedded workbook report',
    cell: { column: 'Book2_A@3', row: 5, value: 3.8, linkedColumns: ['Book2_A@3'] },
  },
  {
    file: 'originlab/HorBox', field: 'data-chart-data', title: 'horizontal quartiles and a new worksheet outlier',
    depthHeader: { column: 'Book1_A', field: 'label', before: '', after: 'Batch 1', count: 6 },
    cell: { column: 'Book1_B', row: 1, value: 9.75, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/BoxStyle', markerGid: 'axes_0.lines_14', field: 'data-chart-data', title: 'quartile boxes with live component legend and outliers',
    cell: { column: 'Book1_A', row: 0, value: 2, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/gradbars', field: 'data-chart-data', title: 'horizontal gradient bars following a changed worksheet maximum',
    cell: { column: 'Book1_B', row: 3, value: 750, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/pColormapLine', field: 'data-chart-data', title: 'polar line with radius-bound colours',
    cell: { column: 'Book1_B', row: 90, value: 28, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/MeanConnBox', field: 'data-chart-data', title: 'six connected worksheet means and their quartile boxes',
    cell: { column: 'Book1_B', row: 0, value: 190, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/Schoeller', field: 'data-chart-data', title: 'worksheet-linked well profiles',
    cell: { column: 'Book1_A', row: 4, value: 'P-05α', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/Notch', field: 'data-chart-data', title: 'notched boxes with recalculated whiskers and outliers',
    cell: { column: 'Book1_A', row: 0, value: 4.25, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/BoxHist', field: 'data-chart-data', title: 'a marginal histogram and five worksheet percentile references',
    cell: { column: 'Book1_A', row: 0, value: 5277, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/IShape', field: 'data-chart-data', title: 'I-shaped boxes with worksheet-driven percentile marks',
    cell: { column: 'Book1_A', row: 0, value: 89, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/BarStick', field: 'data-chart-data', title: 'horizontal observations in an originally empty bin',
    cell: { column: 'Book1_A', row: 26, value: 3.025, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/ScaSmoLines', field: 'data-chart-data', title: 'smoothed lines sharing worksheet observations',
    cell: { column: 'Book1_B', row: 4, value: 1.4, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/ellipse', field: 'data-chart-data', title: 'worksheet-bound ellipse radii',
    cell: { column: 'Book2_C', row: 0, value: 1.2, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'originlab/ErrorRectangle', field: 'data-chart-data', title: 'error rectangles with signed vertical radii',
    cell: { column: 'Book1_D', row: 2, value: -9.5, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/MeanRef', field: 'data-chart-data', title: 'six spectra with individually styled markers',
    cell: { column: 'Book2_C', row: 2, value: 1234, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'originlab/Ternary0at1node', field: 'data-chart-data', title: 'ternary scatter with three worksheet components',
    depthHeader: { column: 'Book1_C', field: 'label', before: '', after: 'Carbon', count: 7 },
    cell: { column: 'Book1_C', row: 2, value: 0.51, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/ColumnLine', field: 'data-chart-data', title: 'grouped columns with connected markers and errors',
    cell: { column: 'Book1_A', row: 2, value: 'Week1', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/BarStyle', field: 'data-chart-data', title: 'grouped columns with worksheet row labels',
    cell: { column: 'Book1_A', row: 1, value: '001', linkedColumns: ['Book1_A'] },
    depthHeader: { column: 'Book1_B', field: 'unit', before: '', after: 'N', count: 6 },
  },
  {
    file: 'originlab/RngLabelsHisto', field: 'data-chart-data', title: 'histogram with literal range labels',
    cell: { column: 'Book1_A@2', row: 1, value: '粒径≤18', linkedColumns: ['Book1_A@2'] },
  },
  {
    file: 'originlab/VarHist', field: 'data-chart-data', title: 'histogram with worksheet-bound bin widths',
    cell: { column: 'Book1_F@2', row: 0, value: 3, linkedColumns: ['Book1_F@2'] },
  },
  {
    file: 'originlab/2Ys_StackedCol', field: 'data-chart-data', title: 'stacked columns on independent left and right axes',
    cell: { column: 'Book1_C', row: 0, value: 0.85, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/gStackedCol', field: 'data-chart-data', title: 'side-by-side stacked columns',
    cell: { column: 'Book1_B', row: 0, value: 33, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/YSharedDoubleX', field: 'data-chart-data', title: 'dual X edges sharing one worksheet trace',
    cell: { column: 'Book1_C', row: 2, value: 3.75, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/XXXYPlanels', field: 'data-chart-data', title: 'three panels sharing one worksheet column',
    depthHeader: { column: 'Book1_D', field: 'comment', before: '', after: 'Shared Y', count: 9 },
    cell: { column: 'Book1_D', row: 2, value: 0.65, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/XXXYPlots', field: 'data-chart-data', title: 'shared worksheet row across three curves',
    depthHeader: { column: 'Book2_D', field: 'comment', before: '', after: 'Shared Y', count: 5 },
    cell: { column: 'Book2_D[0:8]', row: 3, value: 444.5, linkedColumns: ['Book2_D', 'Book2_D[0:9]', 'Book2_D[0:8]'] },
  },
  {
    file: 'originlab/XPSArea', field: 'data-chart-data', title: 'one background sample shared by eight XPS peak areas',
    cell: { column: 'Book1_D', row: 399, value: 18258.4, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/WindVectorStick', field: 'data-chart-data', title: 'wind vectors linked to worksheet directions and magnitudes',
    cell: { column: 'Book4_C@2', row: 9, value: 90, linkedColumns: ['Book4_C@2'] },
  },
  {
    file: 'originlab/arrow', field: 'data-chart-data', title: 'row arrows with two worksheet endpoints',
    cell: { column: 'Book1_C', row: 0, value: 32772, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/gpyramid', field: 'data-chart-data', title: 'a shared group column in two pyramid panels',
    cell: { column: 'Book1_B@2', row: 2, value: 'G1', linkedColumns: ['Book1_B@2'] },
  },
  {
    file: 'originlab/Gantt', field: 'data-chart-data', title: 'task names and floating intervals in a grouped schedule',
    cell: { column: 'Book1_B', row: 0, value: 'Edited item', linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/XOffsetSym', field: 'data-chart-data', title: 'a measured uncertainty on offset scatter symbols',
    cell: { column: 'Book1_E', row: 2, value: 3.45, linkedColumns: ['Book1_E'] },
  },
  { file: 'originlab/PolarHeatmap', field: 'data-chart-grid', title: 'annular matrix cells and angular worksheet labels' },
  { file: 'originlab/HeatmapLabel', field: 'data-chart-grid', title: 'measurements and independently bound heatmap cell labels' },
  { file: 'originlab/triHeatmap', field: 'data-chart-grid', title: 'visible and hidden data in a triangle heatmap' },
  { file: 'originlab/WaferMap', field: 'data-chart-grid', title: 'missing wafer dies and their worksheet boundary' },
  { file: 'flights', field: 'data-chart-grid', title: 'two opposite cells of a matrix heatmap' },
  {
    file: 'originlab/StackedColMultiP', graphPage: 'Graph2', field: 'data-chart-data', title: 'a missing stack segment at its original worksheet row',
    cell: { column: 'Book1_D@2', row: 1, value: 0.2, linkedColumns: ['Book1_D@2'] },
  },
  { file: 'originlab/HeatmapGroup_Preview', graphPage: 'Graph4', field: 'data-chart-grid', title: 'one worksheet cell referenced by five graph pages' },
  {
    file: 'originlab/HeatmapGroup', field: 'data-chart-data', title: 'a worksheet row label on a grouped heatmap',
    cell: { column: 'Book1_A', row: 0, value: 'sample A', linkedColumns: ['Book1_A'] },
  },
]) test(`edit and reopen ${sample.title} from the native Origin copy`, async ({ page, app }, info) => {
  if (sample.file === 'originlab/2Ys_StackedCol') info.setTimeout(info.timeout + 60_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-worksheet-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const storedCounts = sample.file === 'originlab/CornerHist-stored-counts'
    const cornerHistogram = sample.file === 'originlab/CornerHist' || storedCounts
    const meanLineRows: number[] = []
    async function open(file: string, graphPage = sample.graphPage, graph1?: Locator) {
      const imported = page.waitForResponse(r => {
        const url = new URL(r.url())
        return url.pathname === '/api/assets/import' && (!graphPage || url.searchParams.get('page') === graphPage)
      })
      const waitForPanel = await chooseOriginFile(page, file, graphPage)
      if (graphPage) {
        const picker = page.getByRole('dialog')
        if (sample.file === 'originlab/HeatmapGroup_Preview' && path.basename(file) === 'HeatmapGroup_Preview.opju') {
          const thumbnails = picker.locator('button img')
          await expect(thumbnails).toHaveCount(6)
          await thumbnails.evaluateAll(images => Promise.all(images.map(image => (image as HTMLImageElement).decode())))
          await picker.screenshot({ path: info.outputPath('origin-pages.png') })
        }
        if (graph1) {
          const sibling = page.waitForResponse(r => {
            const url = new URL(r.url())
            return url.pathname === '/api/assets/import' && url.searchParams.get('page') === 'Graph2'
          })
          await picker.locator('[data-open-all-origin-pages]').click()
          const response = await sibling
          expect(response.status()).toBe(201)
          const digest = createHash('sha256').update(readFileSync(file)).digest('hex')
          expect(new URL(response.url()).searchParams.get('origin_sha256')).toBe(digest)
          expect(response.request().postDataBuffer()?.length ?? 0).toBe(0)
          const tabs = page.locator('[data-canvas-tab]')
          await expect(tabs).toHaveCount(2)
          const last = tabs.filter({ hasText: 'Graph2' })
          await expect(last).toHaveAttribute('data-active', 'true')
          const stage = page.locator('[data-canvas-stage] [data-object-id]:visible')
          await expect(stage).toHaveCount(1)
          await expect(stage.locator('[data-display="exact"]')).toBeVisible({ timeout: 60000 })
          const secondId = await stage.getAttribute('data-object-id')
          await page.screenshot({ path: info.outputPath('origin-tab-Graph2.png') })
          await stage.click({ button: 'right' })
          await page.locator('[data-quick-item="bind-chart"]').click()
          const worksheet = page.locator('[data-chart-data]')
          await expect(worksheet).toBeEditable()
          const grid = (await worksheet.inputValue()).split('\n').map(row => row.split('\t'))
          const col = grid[0].indexOf('Book2_A')
          expect(col).toBeGreaterThanOrEqual(0)
          expect(Number(grid[9][col])).toBe(9)
          grid[9][col] = '9.25'
          await worksheet.fill(grid.map(row => row.join('\t')).join('\n'))
          await page.locator('[data-chart-bind-action="preview"]').click()
          await page.locator('[data-chart-bind-action="confirm"]').click({ timeout: 60000 })
          await expect(worksheet).toBeHidden()
          await graph1.click()
          await expect(graph1).toHaveAttribute('data-active', 'true')
          await expect(stage).not.toHaveAttribute('data-object-id', secondId!)
          await expect(stage.locator('[data-display="exact"]')).toBeVisible({ timeout: 60000 })
          await page.screenshot({ path: info.outputPath('origin-tab-Graph1.png') })
        } else {
          await picker.getByRole('button', { name: graphPage, exact: true }).click()
        }
      }
      const response = await imported
      expect(response.status()).toBe(201)
      if (storedCounts && file === source) {
        await expect(page.locator('[data-status-live]')).toHaveAttribute('data-status-key', 'canvasDrop.originStoredHistogramCounts')
        await expect(page.locator('[data-status-tone="done"]').filter({ hasText: path.basename(file) })).toBeVisible()
      }
      const rendered = await waitForPanel()
      const chart = rendered.request().postDataJSON()
      if (sample.file === 'originlab/2Ys_StackedCol') {
        const { manifest } = await rendered.json()
        // The left axis keeps its automatic minor arms when the right axis
        // acquires a fixed length. Check the actual inspector values on both opens.
        const left = manifest.elements.find((e: { gid: string }) => e.gid === 'axes_0.yticks')
        expect(left.editable).toEqual(expect.arrayContaining([
          expect.objectContaining({ prop: 'length', value: 6.7 }),
          expect.objectContaining({ prop: 'minor_length', value: 3.3 }),
          expect.objectContaining({ prop: 'minor_step', value: 2500 }),
        ]))
        const right = manifest.elements.find((e: { gid: string }) => e.gid === 'axes_1.yticks')
        expect(right.editable).toEqual(expect.arrayContaining([
          expect.objectContaining({ prop: 'minor_mode', value: 'step' }),
          expect.objectContaining({ prop: 'minor_step', value: file === source ? 0.1 : 0.05 }),
        ]))
      }
      if (sample.file === 'originlab/Ternary0at1node') {
        const labels = await page.evaluate((svg: string) => {
          const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
          return ['fig.texts_3', 'axes_0.legend.texts_0'].map(gid =>
            doc.getElementById(gid)?.querySelector('text')?.textContent)
        }, (await rendered.json()).svg)
        const caption = file.endsWith('-edited.opju') ? 'Carbon' : 'C'
        expect(labels).toEqual([caption, caption])
      }
      if (sample.file === 'originlab/MeanRef') {
        expect(chart.chart.model.axes[0].mean_lines.y.columns).toHaveLength(6)
        const row = await page.evaluate((svg: string) => {
          const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
          const path = doc.getElementById('axes_0.lines_7')?.querySelector('path')
          return Number(path?.getAttribute('d')?.trim().split(/\s+/)[2])
        }, (await rendered.json()).svg)
        expect(Number.isFinite(row)).toBe(true)
        meanLineRows.push(row)
      }
      return chart
    }
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin', sample.file + '.opju')
    // Graph1 reuses the active canvas and keeps that canvas's existing name.
    const saveFromSibling = sample.file === 'originlab/3DBar2Plane'
    const activeTab = page.locator('[data-canvas-tab][data-active="true"]')
    const originalId = saveFromSibling ? await activeTab.getAttribute('data-canvas-tab') : null
    if (saveFromSibling) expect(originalId).toBeTruthy()
    const graph1 = originalId ? page.locator(`[data-canvas-tab="${originalId}"]`) : undefined
    const original = await open(source, sample.graphPage, graph1)
    const panel = page.locator('[data-canvas-stage] [data-object-id]:visible')
    await expect(panel).toHaveCount(1)
    await panel.click({ button: 'right' })
    const inspecting = page.waitForResponse(r => new URL(r.url()).pathname === '/api/svg/chart/inspect')
    await page.locator('[data-quick-item="bind-chart"]').click()
    const scene = await inspecting
    expect(scene.status(), await scene.text()).toBe(200)
    const table = page.locator(`[${sample.field}]`)
    await expect(table).toBeEnabled()
    if (original.chart.model.axes.length > 1) {
      await expect(page.locator('[data-chart-panel-bindings] li')).toHaveCount(original.chart.model.axes.length)
    }
    if (sample.file === 'iris' || sample.file === 'originlab/XPSArea') {
      await page.getByText(/工作表列名与单位|Worksheet names and units/).click()
      const names = page.locator('[data-chart-column-names]')
      if (sample.file === 'iris') {
        for (const label of ['Pooled linear fit', 'fit_lower', 'fit_upper']) await expect(names).toContainText(label)
      } else {
        await expect(names).toContainText('BE [eV]')
      }
      await names.scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath('worksheet-names.png') })
    }
    if (sample.file === 'originlab/Speedometer') {
      const fill = page.locator('[data-vector-head-fill]')
      await expect(fill).toBeChecked()
      await fill.uncheck()
    }
    const header = sample.depthHeader
    if (header) {
      const depth = page.locator(`[data-chart-depth="${header.column}"][data-header-field="${header.field}"]`)
      await expect(page.locator('[data-chart-depth]')).toHaveCount(header.count)
      await expect(depth).toHaveValue(header.before)
      await depth.fill(header.after)
      await depth.scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath('worksheet-depth.png') })
    }
    const initialTable = await table.inputValue()
    const rows = initialTable.split('\n').map(row => row.split('\t'))
    if (sample.file === 'originlab/Speedometer') {
      const category = rows[0].indexOf('Book1_A@2')
      expect(rows[1][category]).toBe('Poor')
      rows[1][category] = 'Low'
    }
    if (sample.file === 'originlab/gradSunburst') {
      await page.getByText(/一级分类配色|Root category colors/).click()
      const rootColor = page.getByRole('dialog').locator('input[type="color"][value="#85adad"]')
      await expect(rootColor).toHaveCount(1)
      await rootColor.fill('#345b9c')
      const minimum = page.locator('[data-ring-layout="min_label_percent"]')
      await expect(minimum).toHaveValue('0.5')
      await minimum.fill('0.3')
      expect(rows[14][rows[0].indexOf('Book1_B')]).toBe('Apr')
      rows[14][rows[0].indexOf('Book1_B')] = 'Mar'
    }
    if (sample.file === 'originlab/PieCat') {
      await page.locator('[data-ring-layout="radius"]').fill('82')
      await page.locator('[data-ring-layout="hole_fraction"]').fill('25')
      await page.locator('[data-ring-layout="sweep_angle"]').fill('270')
    }
    if (sample.file === 'originlab/csunburst') {
      await page.locator('[data-ring-layout="hole_fraction"]').fill('25')
      await page.locator('[data-ring-layout="ring_gap"]').fill('10')
    }
    if (sample.file === 'originlab/3DMap') {
      if (sample.graphPage === 'Graph1') expect(original.chart.model.series[0].height_surface.walls).toHaveLength(2)
      expect(Number(await table.inputValue())).toBeCloseTo(4900.88916, 4)
      await table.fill('4175.5')
      await page.locator('[data-chart-grid-row]').fill('203')
      await page.locator('[data-chart-grid-column]').fill('312')
      await table.fill('5723.25')
    } else if (sample.file === 'originlab/Climate') {
      await expect(table).toHaveValue('NA')
      await table.fill('20.25')
      await page.locator('[data-chart-grid-row]').fill('360')
      await page.locator('[data-chart-grid-column]').fill('720')
      await table.fill('6.1')
      const drawing = original.chart.model.series.find((s: {region?: { shape: string }}) => s.region?.shape === 'polygon')
      const vertices = page.locator('[data-chart-data]')
      const points = (await vertices.inputValue()).split('\n').map(row => row.split('\t'))
      expect(points).toHaveLength(5205)
      const x = points[0].indexOf(drawing.x)
      expect(x).toBeGreaterThanOrEqual(0)
      points[2][x] = '51.25'
      const coast = original.chart.model.series.find((s: {id: string}) => s.id === 'outline1')
      const longitude = points[0].indexOf(coast.x)
      expect(longitude).toBeGreaterThanOrEqual(0)
      points[2026][longitude] = '142.25'
      await vertices.fill(points.map(row => row.join('\t')).join('\n'))
    } else if (sample.file === 'originlab/3DHistogram') {
      expect(rows).toHaveLength(15)
      expect(rows.every(row => row.length === 20)).toBe(true)
      expect(rows[1][3]).toBe('0')
      rows[1][3] = '24'
      const raw = page.locator('[data-chart-data]')
      const observations = (await raw.inputValue()).split('\n').map(row => row.split('\t'))
      expect(observations).toHaveLength(1001)
      const index = observations[0].indexOf('Book1_A')
      expect(Number(observations[1][index])).toBeCloseTo(1044.88)
      observations[1][index] = '838'
      await raw.fill(observations.map(row => row.join('\t')).join('\n'))
    } else if (sample.file === 'originlab/HeatmapGroup_Preview') {
      expect(rows).toHaveLength(5)
      expect(Number(rows[1][2])).toBe(990)
      rows[1][2] = '1050'
    } else if (sample.file === 'originlab/WaferMap') {
      expect(rows.filter(row => row.includes('NA'))).toHaveLength(4)
      expect(rows[1][5]).toBe('0')
      rows[3][2] = 'NA'
      rows[4][4] = '0'
      const boundary = page.locator('[data-chart-data]')
      const points = (await boundary.inputValue()).split('\n').map(row => row.split('\t'))
      const x = points[0].indexOf('FUNC_A')
      expect(x).toBeGreaterThanOrEqual(0)
      points[2][x] = '9.85'
      await boundary.fill(points.map(row => row.join('\t')).join('\n'))
    } else if (sample.file === 'originlab/PolarHeatmap') {
      expect(rows).toHaveLength(7)
      expect(rows.every(row => row.length === 15)).toBe(true)
      rows[0][0] = '5.25'
      rows[3][6] = 'NA'
      rows[6][14] = '7'
      const labels = page.locator('[data-chart-data]')
      const names = (await labels.inputValue()).split('\n')
      expect(names[1]).toBe('LHPP')
      names[1] = '006'
      await labels.fill(names.join('\n'))
    } else if (sample.file === 'originlab/triHeatmap') {
      expect(rows).toHaveLength(8)
      expect(rows.every(row => row.length === 8)).toBe(true)
      expect(original.chart.model.series[0].image_spec.cell_groups.triangle).toBe('lower')
      await expect(page.locator('[data-chart-grid-labels]')).toHaveCount(0)
      rows[0][1] = '0.6'
      rows[1][0] = '-0.25'
    } else if (sample.file === 'originlab/HeatmapLabel') {
      expect(rows).toHaveLength(6)
      rows[0][0] = '-0.75'
      const labels = page.locator('[data-chart-grid-labels]')
      const text = (await labels.inputValue()).split('\n').map(row => row.split('\t'))
      expect(text[0]).toEqual(['***', '**', '***', '***', '***', '***', '', '***'])
      text[0][0] = 'SIG'
      text[5][6] = 'added'
      await labels.fill(text.map(row => row.join('\t')).join('\n'))
    } else if (!sample.cell) {
      expect(rows).toHaveLength(12)
      expect(rows.every(row => row.length === 12)).toBe(true)
      rows[0][0] = '500'
      rows[11][11] = '120'
    } else {
      const { column: key, row, value } = sample.cell
      if (sample.file === 'originlab/BeAfBar') {
        expect(rows).toHaveLength(21)
        expect([...rows[0]].sort()).toEqual([...'ABCDEFGH'].map(key => 'Book1_' + key + '@2'))
        expect(original.chart.model.axes).toHaveLength(3)
      }
      if (sample.file === 'originlab/BeAf2Ys') {
        expect(rows).toHaveLength(8)
        expect(rows[0]).toEqual(['Book1_A', 'Book1_B'])
        expect(original.chart.model.series[0].row_groups.profile_axes).toEqual(['axis', 'right'])
      }
      if (sample.file === 'originlab/Schoeller') {
        expect(rows).toHaveLength(10)
        expect([...rows[0]].sort()).toEqual([...'ABCDEFGH'].map(key => 'Book1_' + key))
        expect(original.chart.model.series[0].row_groups.profile_columns).toHaveLength(7)
      }
      if (sample.file === 'originlab/HorBox') {
        expect(rows[0]).toEqual(['Book1_A', 'Book1_B', 'Book1_C', 'Book1_D', 'Book1_E'])
        expect(original.chart.model.series.filter((s: { quartile_box?: { part: string; orientation: string } }) =>
          s.quartile_box?.part === 'body' && s.quartile_box.orientation === 'horizontal')).toHaveLength(5)
      }
      if (sample.file === 'originlab/Notch') {
        expect(rows[0]).toEqual(['Book1_A', 'Book1_B', 'Book1_C'])
        expect(original.chart.model.series.filter((s: { notched_box?: { part: string } }) => s.notched_box?.part === 'body')).toHaveLength(3)
      }
      if (sample.file === 'originlab/MeanConnBox') {
        expect(rows[0]).toEqual(['Book1_A', 'Book1_B', 'Book1_C', 'Book1_D', 'Book1_E', 'Book1_F'])
        expect(original.chart.model.series.find((s: { id: string }) => s.id === 'means').sample_means.columns).toEqual(rows[0])
      }
      if (sample.file === 'originlab/IShape') {
        expect(rows[0]).toEqual(['Book1_A', 'Book1_B', 'Book1_C', 'Book1_D', 'Book1_E'])
        expect(original.chart.model.series.filter((s: { stored_box_summary?: { calculation?: unknown } }) => s.stored_box_summary?.calculation)).toHaveLength(5)
      }
      if (sample.file === 'penguins_box') expect(rows[0]).not.toContain('plot1_lower')
      const column = rows[0].indexOf(key)
      expect(column).toBeGreaterThanOrEqual(0)
      if (row + 1 === rows.length) rows.push(rows[0].map(() => ''))
      if (sample.file === 'originlab/StackedColMultiP') expect(rows[row + 1][column]).toBe('')
      expect(rows[row + 1][column]).not.toBe(String(value))
      rows[row + 1][column] = String(value)
      for (const [name, extra] of Object.entries(sample.otherCells ?? {})) {
        const other = rows[0].indexOf(name)
        expect(other).toBeGreaterThanOrEqual(0)
        expect(rows[row + 1][other]).toBe('')
        rows[row + 1][other] = String(extra)
      }
    }
    if (sample.file === 'originlab/BoxHist') {
      expect(rows[0]).toEqual(['Book1_A'])
      expect(rows).toHaveLength(262)
      rows.push(['1660'], ['1660'])
    }
    if (sample.file === 'originlab/BoxNWidth') {
      const first = rows[0].indexOf('Book2_A@3')
      const second = rows[0].indexOf('Book2_B@3')
      expect(first).toBeGreaterThanOrEqual(0)
      expect(second).toBeGreaterThanOrEqual(0)
      for (const row of rows.slice(121)) row[first] = ''
      for (const row of rows.slice(125, 129)) row[second] = '8.5'
    }
    if (sample.file === 'originlab/IShape') {
      expect(rows).toHaveLength(94)
      rows.push(['54', '', '', '', ''], ['54', '', '', '', ''])
    }
    if (sample.file === 'originlab/TriContourNoLine') {
      await expect(page.locator('[data-chart-series-field="z"]')).toContainText('Book1_C')
      expect(original.chart.model.series[0].kind).toBe('contour')
    }
    if (sample.field !== 'data-chart-grid-cell') {
      const expected = rows.map(row => row.join('\t')).join('\n')
      const edit = singleCellEdit(initialTable, expected)
      if (edit) {
        await expect(table).toBeEditable()
        await table.focus()
        await table.evaluate((input: HTMLTextAreaElement, { start, end }) => {
          input.setSelectionRange(start, end)
        }, edit)
        await page.keyboard.insertText(edit.value)
      } else {
        await table.fill(expected)
      }
      expect(await table.inputValue()).toBe(expected)
    }
    await page.locator('[data-chart-bind-action="preview"]').click()
    await page.locator('[data-chart-bind-action="confirm"]').click({ timeout: 60000 })
    await expect(table).toBeHidden()
    await panel.click()
    if (sample.file === 'originlab/Gantt') {
      await openElementsTab(page)
      const task = page.locator('[data-el="fig.texts_0"]')
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string; value: unknown}) =>
          p.gid === 'fig.texts_0' && p.prop === 'visible' && p.value === false))
      await task.press('Delete')
      const hot = await rendered
      expect(hot.status()).toBe(200)
      const svg: string = (await hot.json()).svg
      expect(svg).not.toContain('>Edited item</text>')
      expect(svg).not.toContain('>item8</text>')
      expect(svg).toContain('>group1</text>')
    }
    if (sample.file === 'originlab/3DXRD') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0"]').press('ArrowRight')
      const gid = 'axes_0.texts_2'
      await page.locator(`[data-el="${gid}"]`).click()
      const field = page.locator('[data-prop="text"] [data-rich-text="field"]')
      const changed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === gid && p.prop === 'text' && p.value === 'Run one'))
      await field.fill('Run one')
      await field.press('Enter')
      expect((await changed).status()).toBe(200)
      const ink = page.locator('[data-prop="color"] input[data-color-hex]')
      await expect(ink).toBeVisible()
      await editInk(gid, 'color', '#007295', ink)
      await page.locator('[data-el="axes_0.texts_3"]').click()
      await expect(ink).toHaveValue(/#?007295/i)
      await page.locator(`[data-el="${gid}"]`).click()
      await expect(panel.locator('[data-display="exact"]')).toBeVisible()
      await page.screenshot({ path: info.outputPath('band-end-labels.png') })
    }
    let sectorSize: number | undefined
    if (['originlab/PieCat', 'originlab/csunburst', 'originlab/Speedometer'].includes(sample.file)) {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0"]').press('ArrowRight')
      const gid = sample.file === 'originlab/csunburst' ? 'axes_0.ring_1_label_1' : 'axes_0.sector_label_1'
      const caption = sample.file === 'originlab/Speedometer' ? 'Typical' : 'Worksheet row two'
      await page.locator(`[data-el="${gid}"]`).click()
      const field = page.locator('[data-prop="text"] [data-rich-text="field"]')
      const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === gid && p.prop === 'text' && p.value === caption))
      await field.fill(caption)
      await field.press('Enter')
      const hot = await response
      expect(hot.status()).toBe(200)
      if (sample.file === 'originlab/Speedometer') {
        const svg = (await hot.json()).svg
        for (const text of ['Low', 'Typical', 'Good', 'Excellent']) expect(svg).toContain(`>${text}</text>`)
        expect(svg).not.toContain('>Average</text>')
      }
      if (sample.file === 'originlab/csunburst') {
        const size = page.locator('[data-prop="fontsize"] input')
        const resized = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === gid && p.prop === 'fontsize' && typeof p.value === 'number'))
        await size.fill('15')
        await size.press('Enter')
        const result = await resized
        expect(result.status()).toBe(200)
        // The inspector converts from the placed panel to the source page.
        const requested = result.request().postDataJSON().patches.findLast(
          (p: { gid: string; prop: string }) => p.gid === gid && p.prop === 'fontsize').value
        sectorSize = Math.round(requested / 1.2) * 6 / 5
        expect(sectorSize).not.toBeCloseTo(requested, 6)
      }
    }
    const wind = sample.file === 'originlab/WindVectorStick'
    if (wind || sample.file === 'originlab/TriContourNoLine') {
      const label = wind ? 'Wind speed (mm/s)' : 'Measured height (mm)'
      await openElementsTab(page)
      const axis = page.locator('[data-el="axes_1"]')
      await axis.press('ArrowRight')
      await page.locator('[data-el="axes_1.title"]').click()
      const field = page.locator('[data-prop="text"] [data-rich-text="field"]')
      const render = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_1.title' && p.prop === 'text' && p.value === label))
      await field.fill(label)
      await field.press('Enter')
      expect((await render).status()).toBe(200)
      if (wind) {
        const ink = page.locator('[data-prop="color"] input[data-color-hex]')
        await expect(ink).toBeVisible()
        await editInk('axes_1.title', 'color', '#146473', ink)
        await page.screenshot({ path: info.outputPath('scale-title.png') })
      }
    }
    if (sample.file === 'originlab/gcirbar') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0"]').click()
      const offset = page.locator('[data-gid="axes_0"][data-prop="angular_axis_position"] input')
      await expect(offset).toHaveValue('2')
      const painted = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: {prop: string; value: number}) =>
          p.prop === 'angular_axis_position' && p.value === 10))
      await offset.fill('10')
      await offset.press('Enter')
      expect((await painted).status()).toBe(200)
    }
    const editSpatialBars = ['originlab/3DBar2Plane', 'originlab/GL3DFloatBar'].includes(sample.file)
    let depthSize: number | undefined
    let scaleSize: number | undefined
    if (editSpatialBars) {
      await openElementsTab(page)
      const gid = sample.file === 'originlab/3DBar2Plane' ? 'axes_0.barseries_1' : 'axes_0.barseries_0'
      await page.locator(`[data-el="${gid}"]`).click()
      const width = page.locator(`[data-gid="${gid}"][data-prop="bar_width"] input`)
      if (!await width.isVisible()) await page.locator('[data-fold="more"] > button').click()
      await expect(width).toHaveValue('0.4')
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string; value: number}) =>
          p.gid === gid && p.prop === 'bar_width' && p.value === 0.25))
      await width.fill('0.25')
      await width.press('Enter')
      expect((await rendered).status()).toBe(200)
    }
    const editSectionGrid = sample.file === 'originlab/2YsWaterfall3D'
    if (editSpatialBars || editSectionGrid) {
      if (editSectionGrid) await openElementsTab(page)
      await page.locator('[data-el="axes_0"]').click()
      const grid = page.locator('[data-prop="grid_visible"] [role="switch"]')
      if (!await grid.isVisible()) await page.locator('[data-fold="grid"] > button').click()
      await expect(grid).toHaveAttribute('aria-checked', 'true')
      const gridChanged = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_0' && p.prop === 'grid_visible' && p.value === false))
      await grid.click()
      expect((await gridChanged).status()).toBe(200)
    }
    async function changeProjectedDirection(gid: string, value: 'in' | 'inout') {
      const row = page.locator(`[data-gid="${gid}"][data-prop="direction"]`)
      await expect(row.locator('[data-value="out"]')).toHaveAttribute('aria-checked', 'true')
      const rendering = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string; value: string}) =>
          p.gid === gid && p.prop === 'direction' && p.value === value))
      await row.locator(`[data-value="${value}"]`).click()
      expect((await rendering).status()).toBe(200)
      await expect(row.locator(`[data-value="${value}"]`)).toHaveAttribute('aria-checked', 'true')
    }
    const depthRendered = (prop: string, value: unknown, gid = 'axes_0.zticks') => page.waitForResponse(r =>
      new URL(r.url()).pathname === '/api/engine/render' && r.request().postDataJSON()?.patches?.some(
        (p: { gid: string; prop: string; value: unknown }) =>
          p.gid === gid && p.prop === prop && p.value === value))
    async function editDepthPrecision(value: string) {
      const numbers = page.locator('[data-fold="numformat"] > button')
      if (await numbers.getAttribute('aria-expanded') !== 'true') await numbers.click()
      const format = page.locator('[data-gid="axes_0.zticks"][data-prop="format"] [data-select-trigger]')
      await format.click()
      const decimal = depthRendered('format', value)
      await page.locator(`[data-select-option="${value}"]`).click()
      expect((await decimal).status()).toBe(200)
      await expect(format).toHaveText(value)
    }
    if (sample.file === 'originlab/GL3DFloatBar') {
      const gid = 'axes_0.zticks'
      await page.locator(`[data-el="${gid}"]`).click()
      const size = page.locator('[data-tick-labels-body] [data-prop="fontsize"] input')
      const changed = (p: { gid: string; prop: string; value: number }) =>
        p.gid === gid && p.prop === 'fontsize' && p.value !== 18
      const rendering = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some(changed))
      await size.fill('11.32')
      await size.press('Enter')
      const rendered = await rendering
      expect(rendered.status()).toBe(200)
      const requested = rendered.request().postDataJSON().patches.findLast(changed).value
      depthSize = Math.round(requested * 20) / 20
      expect(depthSize).not.toBe(requested)
      const labelColor = page.locator('[data-tick-labels-body] [data-prop="color"] input[data-color-hex]')
      await expect(labelColor).toBeVisible()
      await editInk(gid, 'color', '#087745', labelColor)
      await expect(page.locator('[data-tick-section="axis"] [data-prop="axline_width"]')).toBeVisible()
      await editInk(gid, 'axline_color', '#D42330')
      await expect(page.locator('[data-tick-section="marks"] [data-prop="mark_color"] input[data-color-hex]')).toHaveValue(/#D42330/i)
      await expect(labelColor).toHaveValue(/#087745/i)
      await editInk(gid, 'mark_color', '#1641D8')
      await changeProjectedDirection(gid, 'inout')
      await editDepthPrecision('%.2f')
      await page.screenshot({ path: info.outputPath('projected-depth-size.png') })
    }
    if (sample.file === 'originlab/3DBar2Plane') {
      const gid = 'axes_0.yticks'
      await page.locator(`[data-el="${gid}"]`).click()
      const toggleFold = async (name: string) => {
        const button = page.locator(`[data-fold="${name}"] > button`)
        if (await button.getAttribute('aria-expanded') !== 'true') await button.click()
      }
      const updated = (prop: string, value: unknown) => page.waitForResponse(r =>
        new URL(r.url()).pathname === '/api/engine/render' && r.request().postDataJSON()?.patches?.some(
          (p: { gid: string; prop: string; value: unknown }) => p.gid === gid && p.prop === prop && p.value === value))
      await toggleFold('minor')
      const minor = page.locator(`[data-gid="${gid}"][data-prop="minor_visible"] [role="switch"]`)
      await expect(minor).toHaveAttribute('aria-checked', 'true')
      await changeProjectedDirection(gid, 'in')
      const hidden = updated('minor_visible', false)
      await minor.click()
      expect((await hidden).status()).toBe(200)
      await toggleFold('placement')
      const step = page.locator(`[data-gid="${gid}"][data-prop="major_step"] input`)
      const fractional = updated('major_step', 0.25)
      await step.fill('0.25')
      await step.press('Enter')
      expect((await fractional).status()).toBe(200)
      await page.locator('[data-el="axes_0.zticks"]').click()
      await toggleFold('minor')
      const depth = page.locator('[data-gid="axes_0.zticks"][data-prop="minor_length"] input')
      await expect(depth).toBeVisible()
      await editInk('axes_0.zticks', 'minor_mark_color', '#009C59')
      const shorten = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string; value: number}) =>
          p.gid === 'axes_0.zticks' && p.prop === 'minor_length' && p.value === 0))
      await depth.fill('0')
      await depth.press('Enter')
      expect((await shorten).status()).toBe(200)
      await page.screenshot({ path: info.outputPath('projected-ticks.png') })
    }
    async function editDepthIntervals(gid: string, major: number, nextMajor: number, minor: number, nextMinor: number) {
      for (const [fold, prop, before, value] of [
        ['placement', 'major_step', major, nextMajor],
        ['minor', 'minor_step', minor, nextMinor],
      ] as const) {
        const button = page.locator(`[data-fold="${fold}"] > button`)
        if (await button.getAttribute('aria-expanded') !== 'true') await button.click()
        const input = page.locator(`[data-gid="${gid}"][data-prop="${prop}"] input`)
        await expect(input).toHaveValue(String(before))
        const changed = depthRendered(prop, value, gid)
        await input.fill(String(value))
        await input.press('Enter')
        expect((await changed).status()).toBe(200)
        await expect(input).toHaveValue(String(value))
      }
    }
    if (sample.file === 'originlab/TerDensity') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.lines_0"]').click()
      await editInk('axes_0.lines_0', 'color', '#B33F65')
      await page.screenshot({ path: info.outputPath('component-edge.png') })
    }
    const pairedDepth = sample.file === 'originlab/2ZsXYZBars'
    if (pairedDepth) {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.zticks"]').click()
      await editDepthPrecision('%.1f')
      const primary = depthRendered('minor_step', 5)
      await editDepthIntervals('axes_0.zticks', 20, 25, 10, 5)
      // Hit a printed numeral on the opposite edge, away from the selected right axis.
      // The midpoint of the full projected tick group can be blank.
      const { manifest } = await (await primary).json()
      const far = manifest.elements.find((e: { gid: string }) => e.gid === 'axes_0.z2ticks')
      expect(far.geometry.paths).toHaveLength(7)
      const [a, , b] = far.geometry.paths[3].points
      const surface = panel.locator('[data-display="exact"]')
      await expect(surface).toBeVisible()
      const bounds = (await surface.boundingBox())!
      await page.mouse.click(
        bounds.x + bounds.width * (a[0] + b[0]) / 2,
        bounds.y + bounds.height * (a[1] + b[1]) / 2,
      )
      await expect(page.locator('[data-gid="axes_0.z2ticks"][data-prop="major_step"] input')).toHaveValue('2000')
      await editDepthIntervals('axes_0.z2ticks', 2000, 3000, 1000, 970)
      await page.screenshot({ path: info.outputPath('paired-depth.png') })
      await page.getByRole('button', { name: /编辑两根 Z 轴共用的刻度样式|Edit tick style for both Z axes/ }).click()
      await expect(page.locator('[data-gid="axes_0.zticks"][data-prop="major_step"] input')).toHaveValue('25')
    }
    const symbolLegend = sample.file === 'originlab/MeanRef'
    const changePen = async (gid: string, prop: 'linewidth' | 'markersize', initial: number, desired: string) => {
      await page.locator(`[data-el="${gid}"]`).click()
      const input = page.locator(`[data-gid="${gid}"][data-prop="${prop}"] input`)
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === gid && p.prop === prop && p.value !== initial))
      await input.fill(desired)
      await input.press('Enter')
      const change = await rendered
      expect(change.status()).toBe(200)
      return change.request().postDataJSON().patches.findLast(
        (p: { gid: string; prop: string }) => p.gid === gid && p.prop === prop,
      ).value as number
    }
    let editedMarkerSize: number | undefined
    if (sample.file === 'originlab/glStackedLineSymb') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.zticks"]').click()
      await editInk('axes_0.zticks', 'axline_color', '#087745')
      await expect(page.locator('[data-tick-section="marks"] [data-prop="mark_color"] input[data-color-hex]')).toHaveValue(/#087745/i)
      await editInk('axes_0.zticks', 'mark_color', '#1641D8')
      const labels = page.locator('[data-tick-section="labels"]')
      const bold = labels.locator('[data-prop="weight"] button[aria-pressed]')
      const angle = labels.locator('[data-prop="rotation"] input')
      await expect(bold).toHaveAttribute('aria-pressed', 'false')
      const heavier = depthRendered('weight', 'bold')
      await bold.click()
      expect((await heavier).status()).toBe(200)
      const rotated = depthRendered('rotation', -35)
      await angle.fill('-35')
      await angle.press('Enter')
      expect((await rotated).status()).toBe(200)
      await expect(angle).toHaveValue('-35')
      await expect(bold).toHaveAttribute('aria-pressed', 'true')
      await editDepthPrecision('%.1f')
      await editDepthIntervals('axes_0.zticks', 50, 25, 25, 6)
      await page.screenshot({ path: info.outputPath('waterfall-ticks.png') })
      await page.locator('[data-el="axes_0"]').click()
      const azimuth = page.locator('[data-gid="axes_0"][data-prop="azim"] input')
      const before = await azimuth.inputValue()
      async function changeAzimuth() {
        const render = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string; value: number}) =>
            p.gid === 'axes_0' && p.prop === 'azim' && p.value === 55))
        await azimuth.fill('55')
        await azimuth.press('Enter')
        expect((await render).status()).toBe(200)
      }
      await changeAzimuth()
      await azimuth.blur()
      await page.keyboard.press('ControlOrMeta+z')
      await expect(azimuth).toHaveValue(before)
      await changeAzimuth()
      await azimuth.scrollIntoViewIfNeeded()
      await page.screenshot({ path: info.outputPath('edited-view.png') })
      if (!await page.locator('[data-prop="grid_color"] input[data-color-hex]').isVisible()) {
        await page.locator('[data-fold="grid"] > button').click()
      }
      await editInk('axes_0', 'grid_color', '#007295')
      await page.screenshot({ path: info.outputPath('section-grid.png') })
      // Editing a follower uses the grouped marker size stored on the first Origin plot.
      editedMarkerSize = await changePen('axes_0.lines_7', 'markersize', 12, '16')
      expect(editedMarkerSize).toBeGreaterThan(12)
    }
    if (['originlab/MatrixBubble', 'originlab/RadialBub'].includes(sample.file)) {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.scatter_0"]').click()
      const size = page.locator('[data-gid="axes_0.scatter_0"][data-prop="size"] input')
      const originalArea = await size.inputValue()
      async function fillArea(value: string) {
        const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === 'axes_0.scatter_0' && p.prop === 'size' && p.value === Number(value)))
        await size.fill(value)
        await size.press('Enter')
        expect((await rendered).status()).toBe(200)
      }
      await fillArea('300')
      await size.blur()
      await page.keyboard.press('ControlOrMeta+z')
      await expect(size).toHaveValue(originalArea)
      await fillArea('300')
      if (sample.file === 'originlab/RadialBub') {
        const palette = page.locator('[data-gid="axes_0.scatter_0"][data-prop="cmap"] button[aria-haspopup]')
        await palette.click()
        const recolored = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === 'axes_0.scatter_0' && p.prop === 'cmap' && p.value === 'plasma'))
        await page.getByRole('radio', { name: /plasma/i }).click()
        expect((await recolored).status()).toBe(200)
      } else {
        await page.locator('[data-el="axes_1"]').press('ArrowRight')
        await page.locator('[data-el="axes_1.yticks"]').click()
        await editInk('axes_1.yticks', 'mark_color', '#12AB45')
        await page.screenshot({ path: info.outputPath('scale-ticks.png') })
      }
    }
    if (sample.file === 'originlab/ColormapLine') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_1.colorbar"]').click()
      const outline = page.locator('[data-gid="axes_1.colorbar"][data-prop="outline_visible"] [role="switch"]')
      if (!await outline.isVisible()) await page.locator('[data-fold="more"] > button').click()
      await expect(outline).toHaveAttribute('aria-checked', 'true')
      await editInk('axes_1.colorbar', 'outline_color', '#B33F65')
      await page.screenshot({ path: info.outputPath('scale-outline.png') })
      const ends = page.locator('[data-gid="axes_1.colorbar"][data-prop="extend"] [data-option-grid]')
      await expect(ends.locator('[data-value="neither"]')).toHaveAttribute('aria-checked', 'true')
      const extended = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_1.colorbar' && p.prop === 'extend' && p.value === 'max'))
      const maximum = ends.locator('[data-value="max"]')
      await maximum.click()
      expect((await extended).status()).toBe(200)
      await expect(maximum).toHaveAttribute('aria-checked', 'true')
      for (const [prop, value] of [['vmin', -2], ['vmax', 2]] as const) {
        const field = page.locator(`[data-pair-row="vmin|vmax"] [data-prop="${prop}"] input`)
        const updated = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
            p.gid === 'axes_1.colorbar' && p.prop === prop && p.value === value))
        await field.fill(String(value))
        await field.press('Enter')
        expect((await updated).status()).toBe(200)
      }
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_1.colorbar' && p.prop === 'outline_visible' && p.value === false))
      await outline.click()
      expect((await rendered).status()).toBe(200)
      const size = page.locator('[data-gid="axes_1.colorbar"][data-prop="tick_fontsize"] input')
      const changed = (p: {gid: string; prop: string; value: number}) =>
        p.gid === 'axes_1.colorbar' && p.prop === 'tick_fontsize' && p.value !== 12
      const resized = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some(changed))
      await size.fill('10.32')
      await size.press('Enter')
      const response = await resized
      expect(response.status()).toBe(200)
      const requested = response.request().postDataJSON().patches.findLast(changed).value
      scaleSize = Math.round(requested)
      expect(scaleSize).not.toBe(requested)
      expect(scaleSize).not.toBe(12)
      await editInk('axes_1.colorbar', 'tick_color', '#186A83')
      await page.locator('[data-el="axes_1.yticks"]').click()
      const placement = page.locator('[data-fold="placement"] > button')
      if (await placement.getAttribute('aria-expanded') !== 'true') await placement.click()
      const positions = page.locator('[data-gid="axes_1.yticks"][data-prop="major_values"] input')
      const tickChange = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string }) =>
          p.gid === 'axes_1.yticks' && p.prop === 'major_values'))
      await positions.fill('-2, -1.01, 0, 2')
      await positions.press('Enter')
      expect((await tickChange).status()).toBe(200)
      const numbers = page.locator('[data-fold="numformat"] > button')
      if (await numbers.getAttribute('aria-expanded') !== 'true') await numbers.click()
      const format = page.locator('[data-gid="axes_1.yticks"][data-prop="format"] [data-select-trigger]')
      await format.click()
      const formatted = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: string }) =>
          p.gid === 'axes_1.yticks' && p.prop === 'format' && p.value === '%.2f'))
      await page.locator('[data-select-option="%.2f"]').click()
      expect((await formatted).status()).toBe(200)
      await expect(format).toHaveText('%.2f')
      await page.screenshot({ path: info.outputPath('colour-scale-size.png') })
    }
    if (sample.file === 'originlab/BoxNWidth') {
      await openElementsTab(page)
      const group = page.locator('[data-el="axes_1.xticks"]')
      await group.press('ArrowRight')
      await page.locator('[data-el="axes_1.xticklabels_0"]').click()
      const field = page.locator('[data-prop="text"] [data-rich-text="field"]')
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: string }) =>
          p.gid === 'axes_1.xticklabels_0' && p.prop === 'text' && p.value === 'Sample A'))
      await field.fill('Sample A')
      await field.press('Enter')
      const svg = (await (await rendered).json()).svg
      expect(svg).toContain('>Sample A</text>')
      expect(svg).toContain('>N=120</text>')
      expect(svg).toContain('>N=128</text>')
    }
    let editedTickWidth: number | undefined
    let editedRimWidth: number | undefined
    const rightPens: { gid: string; prop: string; value: number }[] = []
    const leftInk = '#243B72'
    const offsetInk = '#805717'
    const rightInks = { mark_color: '#C43628', minor_mark_color: '#0033E4' }
    async function editInk(gid: string, prop: string, value: string,
      field = page.locator(`[data-gid="${gid}"][data-prop="${prop}"] input[data-color-hex]`)) {
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: string }) =>
          p.gid === gid && p.prop === prop && p.value?.toUpperCase() === value))
      await field.fill(value)
      await field.press('Enter')
      expect((await rendered).status()).toBe(200)
    }
    if (sample.file === 'originlab/2Ys_StackedCol') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0"]').press('ArrowRight')
      await page.locator('[data-el="axes_0.yticks"]').click()
      await editInk('axes_0.yticks', 'mark_color', leftInk)
      await page.locator('[data-el="axes_1"]').press('ArrowRight')
      await page.locator('[data-el="axes_1.yticks"]').click()
      const minor = page.locator('[data-fold="minor"] > button')
      if (await minor.getAttribute('aria-expanded') !== 'true') await minor.click()
      const gap = page.locator('[data-gid="axes_1.yticks"][data-prop="minor_step"] input')
      await expect(gap).toHaveValue('0.1')
      const changedGap = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: typeof rightPens[number]) =>
          p.gid === 'axes_1.yticks' && p.prop === 'minor_step' && p.value === 0.052))
      await gap.fill('0.052')
      await gap.press('Enter')
      expect((await changedGap).status()).toBe(200)
      for (const [prop, value] of [['width', '4'], ['minor_width', '3'], ['minor_length', '2.4']]) {
        const gid = 'axes_1.yticks'
        const input = page.locator(`[data-gid="${gid}"][data-prop="${prop}"] input`)
        const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: typeof rightPens[number]) =>
            p.gid === gid && p.prop === prop && p.value > 2), { timeout: 30000 })
        await input.fill(value)
        await input.press('Enter')
        const response = await rendered
        expect(response.status()).toBe(200)
        // The inspector displays points on the layout. The native project
        // stores the corresponding point values on the original source page.
        const edit = response.request().postDataJSON().patches.findLast(
          (p: typeof rightPens[number]) => p.gid === gid && p.prop === prop,
        )
        rightPens.push({ gid, prop, value: edit.value })
      }
      for (const [prop, value] of Object.entries(rightInks)) {
        await editInk('axes_1.yticks', prop, value)
      }
    }
    const radar = sample.file === 'originlab/CircularRadar' && sample.cell?.row === 5
    if (radar || sample.file === 'originlab/XOffsetSym' || sample.file === 'originlab/BarStyle') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.xticks"]').click()
      const width = page.locator('[data-gid="axes_0.xticks"][data-prop="width"] input')
      const initial = radar ? 1 : 1.5
      expect(original.chart.model.axes[0].tick_marks.x_major.width).toBe(initial)
      await expect(width).toBeEnabled()
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_0.xticks' && p.prop === 'width' && p.value !== initial))
      await width.fill('4.5')
      await width.press('Enter')
      const changed = await rendered
      expect(changed.status()).toBe(200)
      editedTickWidth = changed.request().postDataJSON().patches.find(
        (p: { gid: string; prop: string }) => p.gid === 'axes_0.xticks' && p.prop === 'width',
      ).value
      await editInk('axes_0.xticks', 'mark_color', offsetInk)
    }
    if (radar) {
      await page.locator('[data-el="axes_0.yticks"]').click()
      const step = page.locator('[data-gid="axes_0.yticks"][data-prop="major_step"] input')
      if (!await step.isVisible()) await page.locator('[data-fold="placement"] > button').click()
      const rescale = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_0.yticks' && p.prop === 'major_step' && p.value === 1.5))
      await step.fill('1.5')
      await step.press('Enter')
      expect((await rescale).status()).toBe(200)
      await expect(page.locator('[data-canvas-stage] [data-display="exact"]')).toBeVisible()
      await page.screenshot({ path: info.outputPath('radar-rulers.png') })
    }
    if (sample.file === 'originlab/MeanConnBox') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.xticks"]').click()
      const labels = page.locator('[data-tick-section="labels"]')
      for (const [prop, initial, value] of [['weight', 'true', 'normal'], ['style', 'false', 'italic']]) {
        const toggle = labels.locator(`[data-prop="${prop}"] button[aria-pressed]`)
        await expect(toggle).toHaveAttribute('aria-pressed', initial)
        const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: string }) =>
            p.gid === 'axes_0.xticks' && p.prop === prop && p.value === value))
        await toggle.click()
        expect((await rendered).status()).toBe(200)
      }
    }
    let editedReferenceWidth: number | undefined
    let editedCoastWidth: number | undefined
    const sharedPen: { gid: string; prop: 'linewidth' | 'markersize'; value: number }[] = []
    if (cornerHistogram || sample.file === 'originlab/Climate' || symbolLegend) {
      await openElementsTab(page)
      const lake = sample.file === 'originlab/Climate'
      if (lake) await page.locator('[data-el="axes_0"]').press('ArrowRight')
      if (symbolLegend) {
        // The third spectrum shares both sizes with the first. The inspector uses
        // page points, while Origin stores steps of 1/500 pt before layer scaling.
        const gid = 'axes_0.lines_2'
        for (const [prop, initial, desired] of [['linewidth', 1.32, '3.2'], ['markersize', 1.76, '9.4']] as const) {
          expect(original.chart.model.series[0].style[prop]).toBe(initial)
          const requested = await changePen(gid, prop, initial, desired)
          const value = Math.round(requested * 500 / 0.88) * 176 / 100000
          if (value !== requested) sharedPen.push({ gid, prop, value })
        }
        expect(sharedPen).toHaveLength(2)
      } else if (lake) {
        editedReferenceWidth = await changePen('axes_0.fill_0', 'linewidth', 0.5, '3.5')
        editedCoastWidth = await changePen('axes_0.lines_0', 'linewidth', 0.5, '1.75')
      } else {
        editedReferenceWidth = await changePen('axes_0.lines_2', 'linewidth', original.chart.model.axes[0].identity_line.linewidth, '3.5')
      }
    }
    if (sample.file === 'originlab/Speedometer') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_1"]').press('ArrowRight')
      await page.locator('[data-el="axes_1.xticks"]').click()
      const placement = page.locator('[data-fold="placement"] > button')
      if (await placement.getAttribute('aria-expanded') !== 'true') await placement.click()
      const interval = page.locator('[data-gid="axes_1.xticks"][data-prop="major_step"] input')
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_1.xticks' && p.prop === 'major_step' && p.value === 20))
      await interval.fill('20')
      await interval.press('Enter')
      expect((await rendered).status()).toBe(200)
      const width = page.locator('[data-gid="axes_1.xticks"][data-prop="width"] input')
      const penRender = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_1.xticks' && p.prop === 'width' && p.value !== 1))
      await width.fill('3')
      await width.press('Enter')
      const changedPen = await penRender
      expect(changedPen.status()).toBe(200)
      editedRimWidth = changedPen.request().postDataJSON().patches.find(
        (p: { gid: string; prop: string }) => p.gid === 'axes_1.xticks' && p.prop === 'width',
      ).value
      expect(editedRimWidth).toBeGreaterThan(1)
      const background = page.locator('[data-gid="axes_1.xticks"][data-prop="bbox_visible"] [role="switch"]')
      const labelRender = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: boolean }) =>
          p.gid === 'axes_1.xticks' && p.prop === 'bbox_visible' && p.value === false))
      await background.click()
      expect((await labelRender).status()).toBe(200)
      await page.locator('[data-el="axes_1.yticks"]').click()
      const radial = page.locator('[data-gid="axes_1.yticks"][data-prop="major_step"] input')
      const ringRender = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_1.yticks' && p.prop === 'major_step' && p.value === 12.5))
      await radial.fill('12.5')
      await radial.press('Enter')
      expect((await ringRender).status()).toBe(200)
    }
    if (sample.markerGid) {
      await openElementsTab(page)
      await page.locator(`[data-el="${sample.markerGid}"]`).click()
      const field = page.locator(`[data-gid="${sample.markerGid}"][data-prop="marker"]`)
      await field.locator('button').filter({ has: page.locator('[data-marker-preview]') }).click()
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === sample.markerGid && p.prop === 'marker' && p.value === 'D'))
      await page.locator('[data-option-grid] [data-value="D"]').click()
      expect((await rendered).status()).toBe(200)
    }
    let vertexSize: number | undefined
    let frameWidth: number | undefined
    if (sample.file === 'originlab/Ternary0at1node') {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.legend"]').click()
      const pen = page.locator('[data-gid="axes_0.legend"][data-prop="frame_linewidth"] input')
      const painting = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_0.legend' && p.prop === 'frame_linewidth' && p.value > 0.5))
      await pen.fill('1.5')
      await pen.press('Enter')
      const rendered = await painting
      expect(rendered.status()).toBe(200)
      frameWidth = rendered.request().postDataJSON().patches.findLast(
        (p: { gid: string; prop: string }) => p.gid === 'axes_0.legend' && p.prop === 'frame_linewidth').value
      expect(frameWidth).toBeGreaterThan(0.5)
      await expect.poll(async () => Number(await pen.inputValue())).toBeCloseTo(1.5, 2)
      await page.screenshot({ path: info.outputPath('legend-frame.png') })
      await page.locator('[data-el="axes_0.yticks"]').click()
      const step = page.locator('[data-gid="axes_0.yticks"][data-prop="major_step"] input')
      if (!await step.isVisible()) await page.locator('[data-fold="placement"] > button').click()
      const rescale = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_0.yticks' && p.prop === 'major_step' && p.value === 0.2))
      await step.fill('0.2')
      await step.press('Enter')
      expect((await rescale).status()).toBe(200)
      await page.locator('[data-el="axes_0.zticks"]').click()
      const baseStep = page.locator('[data-gid="axes_0.zticks"][data-prop="major_step"] input')
      if (!await baseStep.isVisible()) await page.locator('[data-fold="placement"] > button').click()
      const baseChanged = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === 'axes_0.zticks' && p.prop === 'major_step' && p.value === 0.125))
      await baseStep.fill('0.125')
      await baseStep.press('Enter')
      expect((await baseChanged).status()).toBe(200)
      await page.screenshot({ path: info.outputPath('base-ticks.png') })
    }
    let legendSize: number | undefined
    const originalLegendSize = original.patches?.findLast((p: { gid: string; prop: string }) =>
      p.gid === 'axes_0.legend' && p.prop === 'fontsize')?.value
    const scaledLegend = sample.file === 'originlab/gStackedCol'
    if (symbolLegend || scaledLegend || ['iris', 'originlab/2ZsXYZBars', 'originlab/3DBar2Plane'].includes(sample.file)) {
      expect(typeof originalLegendSize).toBe('number')
      if (scaledLegend) expect(originalLegendSize).toBe(18.26)
      if (symbolLegend) {
        expect(originalLegendSize).toBe(19.36)
        expect(original.patches).toContainEqual({ gid: 'axes_0.legend', prop: 'edgecolor', value: 'none' })
      }
      const rail = page.locator('[data-rail="style"]')
      if (await rail.getAttribute('aria-expanded') !== 'true') await rail.click()
      const input = page.locator('[data-style-cell="legend.size"] input')
      await expect(input).toBeEnabled()
      const rendering = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === 'axes_0.legend' && p.prop === 'fontsize' && p.value !== originalLegendSize))
      await input.fill(sample.file === 'originlab/3DBar2Plane' ? '10' : '12')
      await input.press('Enter')
      const rendered = await rendering
      expect(rendered.status()).toBe(200)
      legendSize = rendered.request().postDataJSON().patches.findLast(
        (p: { gid: string; prop: string }) => p.gid === 'axes_0.legend' && p.prop === 'fontsize').value
    }
    const draggedTitle = new Map([
      ['iris', sample.cell?.column === 'Book2_I' ? 'axes_0.xlabel' : 'axes_0.ylabel'],
      ['originlab/BoxHist', 'axes_0.xlabel'],
      ['originlab/Ternary0at1node', 'fig.texts_2'],
    ]).get(sample.file)
    const wrappedTitle = sample.file === 'iris' && draggedTitle === 'axes_0.xlabel'
      ? 'Sepal length\n(cm)'
      : undefined
    const bottomTickRotation = wrappedTitle ? 45 : sample.file === 'originlab/BarStyle' ? 20 : undefined
    let scaledTick: { gid: string; prop: string; value: number } | undefined
    if (bottomTickRotation !== undefined || scaledLegend) {
      await openElementsTab(page)
      const ticks = 'axes_0.xticks'
      await page.locator(`[data-el="${ticks}"]`).click()
      const prop = scaledLegend ? 'fontsize' : 'rotation'
      const value = scaledLegend ? 16 : bottomTickRotation
      const input = page.locator(`[data-tick-labels-body] [data-prop="${prop}"] input`)
      // The inspector uses the layout's printed size. The render request
      // carries page points before the Origin layer scale is inverted.
      const changed = (p: { gid: string; prop: string; value: number }) =>
        p.gid === ticks && p.prop === prop && (scaledLegend ? p.value !== 14.94 : p.value === value)
      if (scaledLegend) expect(original.patches).toContainEqual({ gid: ticks, prop, value: 14.94 })
      const rendering = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some(changed))
      await input.fill(String(value))
      await input.press('Enter')
      const rendered = await rendering
      expect(rendered.status()).toBe(200)
      if (scaledLegend) {
        const requested = rendered.request().postDataJSON().patches.findLast(changed).value
        scaledTick = { gid: ticks, prop, value: Math.round(requested / 0.83) * 83 / 100 }
        expect(scaledTick.value).not.toBe(requested)
      }
    }
    if (draggedTitle) {
      await openElementsTab(page)
      const row = page.locator(`[data-el="${draggedTitle}"]`)
      if (sample.file === 'originlab/BoxHist') {
        await row.click({ button: 'right' })
        const shown = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          !r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === draggedTitle && p.prop === 'visible' && p.value === false))
        await page.getByRole('menuitem', { name: /恢复显示|Show again/ }).click()
        expect((await shown).status()).toBe(200)
      }
      await row.click()
      if (wrappedTitle) {
        const field = page.locator('[data-prop="text"]')
        await field.locator('[data-rich-action="mode"]').click()
        const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === draggedTitle && p.prop === 'text' && p.value === wrappedTitle))
        await field.locator('[data-rich-source]').fill(wrappedTitle)
        expect((await rendered).status()).toBe(200)
        await field.locator('[data-rich-action="mode"]').click()
      }
      if (sample.file === 'originlab/Ternary0at1node') {
        const size = page.locator('[data-prop="fontsize"] input')
        const resized = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
            p.gid === draggedTitle && p.prop === 'fontsize' && typeof p.value === 'number'))
        await size.fill('18.2')
        await size.press('Enter')
        const response = await resized
        expect(response.status()).toBe(200)
        vertexSize = response.request().postDataJSON().patches.findLast(
          (p: { gid: string; prop: string }) => p.gid === draggedTitle && p.prop === 'fontsize').value
        expect(vertexSize).toBeGreaterThan(original.chart.model.texts[2].fontsize)
      }
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
      const moved = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string }) =>
          p.gid === draggedTitle && p.prop === 'pos_frac'))
      await page.keyboard.press('Shift+ArrowRight')
      expect((await moved).status()).toBe(200)
    }
    const resizeNetwork = sample.file === 'originlab/CorrelationNetwork' && sample.cell?.column === 'ProteinConsum_B@2'
    const resizeScale = sample.file === 'flights'
    let resizedWidth: number | undefined
    if (resizeNetwork || resizeScale) {
      const target = resizeScale ? 'axes_1' : 'axes_0'
      await openElementsTab(page)
      await page.locator(`[data-el="${resizeScale ? 'axes_1.colorbar' : target}"]`).click()
      const east = page.locator('[data-element-handle="e"]').last()
      await expect(east).toBeVisible()
      const right = (await east.boundingBox())!
      const left = (await page.locator('[data-element-handle="w"]').last().boundingBox())!
      const x = right.x + right.width / 2, y = right.y + right.height / 2
      const resized = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string }) => p.gid === target && p.prop === 'position'))
      await page.mouse.move(x, y)
      await page.keyboard.down('Control')
      try {
        await page.mouse.down()
        await page.mouse.move(x - (right.x - left.x) * 0.23, y, { steps: 10 })
        await page.mouse.up()
      } finally {
        await page.keyboard.up('Control')
      }
      const rendered = await resized
      expect(rendered.status()).toBe(200)
      const viewport = rendered.request().postDataJSON().patches.findLast(
        (p: { gid: string; prop: string }) => p.gid === target && p.prop === 'position').value
      resizedWidth = viewport[2] * 6432 * 0.12
    }
    const saveCopy = () => saveOriginCopy(page,
      saveFromSibling ? { screenshot: info.outputPath('save-both-pages.png') } : undefined)
    if (saveFromSibling) await page.locator('[data-canvas-tab]').filter({ hasText: 'Graph2' }).click()
    let saved = await saveCopy()
    const previewAxes = async (code: string, patches?: unknown[]) => {
      expect(saved.status()).toBe(409)
      const preview = await saved.json()
      expect(preview.code).toBe(code)
      if (patches) expect(preview.params.patches).toEqual(patches)
      await page.getByRole('button', { name: /预览 Origin 坐标轴|Preview Origin axes/ }).click()
      saved = await saveCopy()
      return preview.params.patches
    }
    if (sample.file === 'originlab/glStackedLineSymb' || rightPens.length || pairedDepth) {
      await previewAxes('origin_copy_minor_step', [rightPens.length
        ? { gid: 'axes_1.yticks', prop: 'minor_step', value: 0.05 }
        : pairedDepth
          ? { gid: 'axes_0.z2ticks', prop: 'minor_step', value: 1000 }
          : { gid: 'axes_0.zticks', prop: 'minor_step', value: 6.25 }])
    }
    if (sample.file === 'originlab/csunburst') {
      expect(saved.status()).toBe(409)
      const suggestion = await saved.json()
      expect(suggestion.code).toBe('origin_copy_sector_size')
      expect(suggestion.params.patches).toEqual([{ gid: 'axes_0.ring_1_label_1', prop: 'fontsize', value: sectorSize }])
      await page.getByRole('button', { name: /预览扇区标签|Preview sector labels/ }).click()
      saved = await saveCopy()
    }
    if (rightPens.length && saved.status() === 409) {
      const [length] = await previewAxes('origin_copy_scale_tick_length', [
        { gid: 'axes_1.yticks', prop: 'minor_length', value: expect.any(Number) },
      ])
      rightPens[2] = length
    }
    if ((resizeNetwork || resizeScale) && saved.status() === 409) {
      await previewAxes('origin_copy_viewport')
    }
    if (draggedTitle) {
      await previewAxes('origin_copy_title_position', [{ gid: draggedTitle, prop: 'pos_frac', value: [expect.any(Number), expect.any(Number)] }])
    }
    if (scaleSize !== undefined) {
      const gid = 'axes_1.yticks'
      await previewAxes('origin_copy_scale_ticks', [
        { gid, prop: 'major_mode', value: 'fixed' },
        { gid, prop: 'major_step', value: 0 },
        { gid, prop: 'major_values', value: [-2, -1, 0, 2] },
      ])
    }
    if (depthSize !== undefined || scaleSize !== undefined) {
      await previewAxes('origin_copy_axis_font', [scaleSize !== undefined
        ? { gid: 'axes_1.colorbar', prop: 'tick_fontsize', value: scaleSize }
        : { gid: 'axes_0.zticks', prop: 'fontsize', value: depthSize }])
    }
    if (scaledLegend) {
      await previewAxes('origin_copy_axis_font', [scaledTick])
    }
    if (symbolLegend) await previewAxes('origin_copy_axis_points', sharedPen)
    if (legendSize !== undefined && (symbolLegend || scaledLegend || !Number.isInteger(legendSize))) {
      expect(saved.status()).toBe(409)
      const suggested = await saved.json()
      if (saveFromSibling) {
        expect(suggested.code).toBe('origin_copy_page_failed')
        expect(suggested.params.page).toBe('Graph1')
        expect(suggested.params.reason).toBe('origin_copy_legend_size')
      } else {
        expect(suggested.code).toBe('origin_copy_legend_size')
      }
      const advice = saveFromSibling ? suggested.params.cause : suggested.params
      if (scaledLegend) expect(advice.legend_scales).toEqual({ 'axes_0.legend': 0.83 })
      if (symbolLegend) {
        expect(advice.legend_scales).toEqual({ 'axes_0.legend': 0.88 })
        expect(advice.half_point_legends).toEqual(['axes_0.legend'])
        legendSize = Math.max(1, Math.round(legendSize / 0.44)) * 44 / 100
      } else {
        legendSize = scaledLegend
          ? Math.max(1, Math.round(legendSize / 0.83)) * 83 / 100
          : Math.max(1, Math.round(legendSize))
      }
      if (saveFromSibling) expect(legendSize).not.toBe(originalLegendSize)
      expect(advice.patches).toEqual([{ gid: 'axes_0.legend', prop: 'fontsize', value: legendSize }])
      await page.getByRole('button', { name: /预览 Origin 图例|Preview Origin legend/ }).click()
      if (graph1) {
        await expect(graph1).toHaveAttribute('data-active', 'true')
        await expect(page.getByRole('img', { name: '3DBar2Plane - Graph1', exact: true })).toBeVisible()
      }
      saved = await saveCopy()
    }
    expect(saved.status(), await saved.text()).toBe(201)
    const receipt = await saved.json()
    if (sample.file === 'originlab/3DBar2Plane') {
      expect(saved.request().postDataJSON().pages.map((p: {origin_source: {page: string}}) => p.origin_source.page)).toEqual(['Graph1', 'Graph2'])
      expect(receipt.pages).toEqual(['Graph1', 'Graph2'])
      expect(receipt.file).toBe('3DBar2Plane-edited.opju')
    }
    if (sample.file === 'originlab/HeatmapGroup_Preview') {
      expect(receipt.sibling_previews).toEqual({ Graph1: 'updated', Graph2: 'updated', Graph3: 'updated', Graph5: 'updated' })
    }
    if (sample.file === 'originlab/Delaunay') expect(receipt.preview).toBe('updated')
    if (sample.file === 'iris') expect(receipt.preview).toBe('absent')
    if (sample.widenedColumn) {
      expect(receipt.widened_columns).toEqual([sample.widenedColumn])
      await expect(page.locator('[data-toast-layout="pill"]').filter({ hasText: /Book2_A 已改用双精度|double precision for Book2_A/ })).toBeVisible()
    }
    if (sample.file === 'originlab/VarHist' || cornerHistogram) {
      expect(receipt.preview).toBe('updated_with_secondary')
      await expect(page.getByText(/深色缩略图仍显示原图|dark thumbnail still shows the original/)).toBeVisible()
    }
    if (sample.file === 'originlab/clusterscatters') {
      expect(receipt.preview).toBe('retained')
      await expect(page.getByText(/工程保留了原缩略图|project keeps its original thumbnail/)).toBeVisible()
    }
    const file = path.join(project, 'tavottofile', 'export', receipt.file)
    copyFileSync(file, info.outputPath('edited.opju'))
    const cold = await open(file)
    if (cornerHistogram) {
      expect(original.chart.model.axes[0].identity_line.linewidth).toBe(2)
      expect(editedReferenceWidth).toBeGreaterThan(2)
    }
    if (header) {
      const metadata = original.chart.model.column_metadata ?? {}
      const aliases = Object.keys(original.chart.model.dataset.columns).filter(column =>
        (original.chart.model.column_views?.[column]?.column ?? column) === header.column)
      expect(cold.chart.model.column_metadata).toEqual({
        ...metadata, ...Object.fromEntries(aliases.map(key => [key, { ...metadata[key], [header.field]: header.after }])),
      })
      if (sample.file === 'originlab/XXXYPlots' || sample.file === 'originlab/XXXYPlanels') {
        const legends = cold.chart.binding.legend as NonNullable<ChartBinding['legend']>
        const columns = legends.flatMap(legend => legend.entries.map(entry => entry.worksheet_label?.column))
        expect(columns).toEqual(Array(3).fill(header.column))
      }
    }
    if (sample.file === 'originlab/BarStyle') {
      expect(cold.chart.model.axes[0]).toMatchObject({
        ylabel: 'Male (N)',
        axis_label_links: { y: { column: 'Book1_B', include_unit: true } },
      })
      for (const gid of ['axes_0.xlabel', 'axes_0.xticks']) {
        expect(cold.patches).toContainEqual({ gid, prop: 'fontfamily', value: 'Arial' })
      }
    }
    if (sample.file === 'originlab/MeanConnBox') {
      expect(cold.patches).toContainEqual({ gid: 'axes_0.xticks', prop: 'style', value: 'italic' })
      expect(cold.patches).not.toContainEqual({ gid: 'axes_0.xticks', prop: 'weight', value: 'bold' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.yticks', prop: 'weight', value: 'bold' })
    }
    const binding = structuredClone(original.chart.binding)
    if (sample.file === 'originlab/Ternary0at1node') {
      await page.locator('[data-document-menu]').click()
      const packed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/package')
      await page.locator('[data-export-origin-package]').click()
      const receipt = await packed
      expect(receipt.status()).toBe(200)
      expect(receipt.request().postDataJSON().include_origin_projects).toBe(true)
      const { url } = await receipt.json()
      const download = await page.request.get(new URL(url, receipt.url()).href)
      expect(download.ok()).toBe(true)
      const archive = await download.body()
      const inspected = await page.request.post(new URL('/api/package/inspect', receipt.url()).href, {
        multipart: { package: { name: 'Phase.tavotto', mimeType: 'application/zip', buffer: archive } },
      })
      expect(inspected.ok()).toBe(true)
      const rows = (await inspected.json()).manifest.assets as { kind: string; sha256: string }[]
      const origins = rows.filter(r => r.kind === 'origin_source').map(r => r.sha256)
      const expected = [source, file].map(p => createHash('sha256').update(readFileSync(p)).digest('hex'))
      expect(origins.sort()).toEqual(expected.sort())
      expect(cold.patches).toContainEqual({ gid: 'axes_0.legend', prop: 'frame_linewidth', value: frameWidth })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'major_step', value: 0.125 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.yticks', prop: 'major_step', value: 0.2 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.xticks', prop: 'major_step', value: 0.25 })
      expect(cold.chart.model.texts[2]).toMatchObject({ fontsize: vertexSize, font_cell_edge: 'bottom' })
      // Moving a figure annotation changes the source SVG coordinates on reimport.
      expect(cold.chart.model.scene_digest).not.toBe(original.chart.model.scene_digest)
      binding.scene_digest = cold.chart.model.scene_digest
    }
    if (legendSize !== undefined) {
      expect(cold.patches).toContainEqual({ gid: 'axes_0.legend', prop: 'fontsize', value: legendSize })
      const rect = cold.chart.binding.legend[0].rect
      expect(rect[0]).toBe(binding.legend[0].rect[0])
      expect(Math.sign(rect[3] - binding.legend[0].rect[3])).toBe(Math.sign(legendSize - originalLegendSize))
      // The native text box follows the resized legend. All series links and other bindings survive.
      binding.legend[0].rect = rect
    }
    if (['originlab/3DConLine', 'originlab/XXXYPlots', 'originlab/XXXYPlanels', 'originlab/StackedBarMap', 'originlab/PStackedBarMap', 'originlab/Ternary0at1node'].includes(sample.file)) {
      for (const [i, legend] of binding.legend.entries()) {
        const width = cold.chart.binding.legend[i].rect[2]
        expect(width).toBeGreaterThan(legend.rect[2])
        // Each layer grows its own box while keeping the original sample gap.
        legend.rect[2] = width
        const gap = (patch: { gid: string; prop: string }) => patch.gid === `axes_${i}.legend` && patch.prop === 'handletextpad'
        expect(cold.patches.findLast(gap)).toEqual(original.patches.findLast(gap))
      }
    }
    expect(cold.chart.binding).toEqual(binding)
    const axes = structuredClone(original.chart.model.axes)
    if (sample.file === 'originlab/TerDensity') {
      expect(axes[0].direction_arrows[0].tick_axis).toBe('x')
      axes[0].direction_arrows[0].pen.color = '#B33F65'
      axes[0].tick_marks.x_major.color = '#B33F65'
      axes[0].tick_marks.x_minor.color = '#B33F65'
      expect(cold.patches).not.toContainEqual(expect.objectContaining({ gid: 'axes_0.xticks', prop: 'color' }))
    }
    if (pairedDepth) {
      const projection = axes[0].depth_projection
      projection.step = 25
      projection.camera.spatial_ticks.minor.depth_count = 4
      projection.secondary_z.step = 3000
      projection.secondary_z.minor_count = 2
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'format', value: '%.1f' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'minor_step', value: 5 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.z2ticks', prop: 'minor_step', value: 1000 })
    }
    if (sample.file === 'originlab/GL3DFloatBar') {
      expect(axes[0].spatial_titles[2].worksheet_label.column).toBe('Book1_C')
      axes[0].spatial_titles[2].text = 'C (kg)'
      axes[0].tick_marks = {
        z_major: { near: true, far: false, direction: 'inout' },
        z_minor: { near: true, far: false, direction: 'inout' },
      }
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'length', value: 8 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'format', value: '%.2f' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'minor_length', value: 4 })
    }
    if (sample.file === 'originlab/3DBar2Plane') {
      axes[0].tick_marks = {
        y_major: { near: true, far: false, direction: 'in' },
        y_minor: { near: true, far: false, direction: 'in' },
      }
    }
    if (sample.file === 'originlab/BarStyle') axes[0].ylabel = 'Male (N)'
    if (wrappedTitle) axes[0].xlabel = wrappedTitle
    if (scaledLegend) expect(cold.patches).toContainEqual(scaledTick)
    if (bottomTickRotation !== undefined) {
      expect(cold.chart.model.axes[0].tick_label_pad?.x?.anchor).toBe('auto')
      expect(cold.patches).toContainEqual({ gid: 'axes_0.xticks', prop: 'rotation', value: bottomTickRotation })
    }
    if (sample.file === 'originlab/2Ys_StackedCol') {
      delete axes[1].minor_tick_length_ratio
      axes[1].linear_ticks.y.minor_count = 3
      for (const edit of rightPens) expect(cold.patches).toContainEqual(edit)
      axes[0].tick_marks.y_major.color = leftInk
      axes[1].tick_marks.y_major.color = rightInks.mark_color
      axes[1].tick_marks.y_minor.color = rightInks.minor_mark_color
    }
    if (resizeNetwork && resizedWidth !== undefined) {
      const width = cold.chart.model.axes[0].rect[2]
      expect(width).toBeLessThan(axes[0].rect[2] * 0.9)
      expect(Math.abs(width - resizedWidth)).toBeLessThan(0.13)
      axes[0].rect[2] = width
    }
    if (sample.file === 'originlab/Speedometer') {
      axes[1].polar.radial_grid.step = 12.5
      expect(cold.patches).toContainEqual({ gid: 'axes_1.xticks', prop: 'bbox_visible', value: false })
      axes[1].polar.angular_ticks.step = 20
      axes[1].polar.angular_ticks.rim.linewidth = editedRimWidth
    }
    if (sample.file === 'originlab/3DXRD') {
      const labels = axes[0].band_end_labels
      expect(labels.items).toHaveLength(20)
      expect(labels.items[0]).toEqual({ series_end: 'band1', text: 'B', visible: true })
      labels.items[0].text = 'Run one'
      labels.color = '#007295'
    }
    if (editSpatialBars || editSectionGrid) axes[0].spatial_major_grid.visible = false
    if (sample.file === 'originlab/glStackedLineSymb') {
      axes[0].spatial_major_grid.color = '#007295'
      expect(axes[0].spatial_major_grid.projection.faces).toEqual(['sections'])
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'axline_color', value: '#087745' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'mark_color', value: '#1641D8' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'weight', value: 'bold' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'rotation', value: -35 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'format', value: '%.1f' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'major_step', value: 25 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'minor_step', value: 6.25 })
      axes[0].depth_projection.step = 25
      axes[0].depth_projection.camera.spatial_ticks.minor.depth_count = 3
      axes[0].depth_projection.camera.view.azim = 55
      expect(axes[0].spatial_titles[1].worksheet_label).toMatchObject({ column: 'Book1_B', prefer_comment: true })
      axes[0].spatial_titles[1].text = '250'
    }
    if (sample.file === 'originlab/HorBox') {
      expect(axes[0].axis_label_links.x.column).toBe('Book1_A')
      expect(axes[0].row_tick_labels.y[0].column).toBe('Book1_A')
      axes[0].xlabel = 'Batch 1'
    }
    if (radar) axes[0].polar.radial_step = 1.5
    if (editedTickWidth !== undefined) {
      axes[0].tick_marks.x_major.width = editedTickWidth
      axes[0].tick_marks.x_major.color = offsetInk
    }
    if (cornerHistogram) axes[0].identity_line.linewidth = editedReferenceWidth
    if (sample.file === 'originlab/BoxNWidth') axes[0].tick_label_table.labels[0] = 'Sample A'
    if (sample.file === 'originlab/Ternary0at1node') {
      const initial = original.chart.model.texts[2]
      const moved = cold.chart.model.texts[2]
      expect(moved.text).toBe(initial.text)
      expect(moved.x).toBeGreaterThan(initial.x)
      expect(moved.y).toBeCloseTo(initial.y, 6)
    } else if (draggedTitle) {
      const field = draggedTitle === 'axes_0.xlabel' ? 'xlabel_tick_clearance' : 'left_ylabel_layout'
      const [x, y] = cold.chart.model.axes[0][field].offset_pt
      expect(x).toBeGreaterThan(axes[0][field].offset_pt[0])
      expect(y).toBe(axes[0][field].offset_pt[1])
      axes[0][field].offset_pt = [x, y]
      expect(cold.patches).not.toContainEqual({ gid: draggedTitle, prop: 'visible', value: false })
    }
    if (sample.file === 'originlab/gcirbar') axes[0].inner_angular_axis.position = 10
    expect(cold.chart.model.axes).toEqual(axes)
    const series = structuredClone(original.chart.model.series)
    if (resizeScale && resizedWidth !== undefined) {
      const scale = series[0].image_spec
      const actual = cold.chart.model.series[0].image_spec
      const width = actual.colorbar_rect[2]
      expect(width).toBeLessThan(scale.colorbar_rect[2] * 0.9)
      expect(Math.abs(width - resizedWidth)).toBeLessThan(0.2)
      expect(actual.colorbar_style.label_cell.strip_percent).toBeLessThan(scale.colorbar_style.label_cell.strip_percent)
      // Keep both overflow swatches, the full height and the attachment.
      scale.colorbar_rect[2] = width
      scale.colorbar_style.label_cell.strip_percent = actual.colorbar_style.label_cell.strip_percent
    }
    if (storedCounts) {
      expect(series[1].sample_histogram.cache.counts).toEqual([6, 3, 3, 3, 0, 0])
      delete series[1].sample_histogram.cache
    }
    if (resizeNetwork) {
      const scale = series[0].stroke_scale
      const { x: fraction, unit_pt: unit } = scale.colorbar_style.layer_anchor
      scale.colorbar_rect[0] = unit * Math.round((axes[0].rect[0] + axes[0].rect[2] * fraction) / unit)
    }
    if (sample.file === 'originlab/Speedometer') {
      series[0].pie.labels.rows = { '1': { text: 'Typical' } }
      series[1].event_span.filled_head = false
    }
    if (sample.file === 'originlab/gradSunburst') {
      series[0].pie.colors[0] = '#345B9C'
      series[0].pie.min_label_percent = Math.fround(0.3)
      expect(cold.chart.binding.legend[0].entries.map((entry: { member: number }) => entry.member)).toEqual([0, 1, 2, 3])
    }
    if (sample.file === 'originlab/PieCat') {
      Object.assign(series[0].pie, { radius: 0.82, hole_fraction: 0.25, sweep_angle: 270 })
      series[0].pie.labels.rows = { '1': { text: 'Worksheet row two' } }
    }
    if (sample.file === 'originlab/csunburst') {
      series[0].pie.hole_fraction = 0.25
      series[0].pie.ring_gap = 0.1
      series[0].pie.ring_labels[0].rows = { '1': { text: 'Worksheet row two', fontsize: sectorSize } }
    }
    if (sample.file === 'originlab/3DBar2Plane') {
      expect(series[0].bar_plane.width_fraction).toBe(0.8)
      expect(series[1].bar_plane.width_source).toBe(series[0].id)
      expect(cold.patches).toContainEqual({ gid: 'axes_0.yticks', prop: 'minor_visible', value: false })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.yticks', prop: 'major_step', value: 0.25 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'minor_length', value: 0 })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'minor_mark_color', value: '#009C59' })
      series[0].bar_plane.width_fraction = 0.5
    }
    if (sample.file === 'originlab/GL3DFloatBar') {
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'color', value: '#087745' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'axline_color', value: '#D42330' })
      expect(cold.patches).toContainEqual({ gid: 'axes_0.zticks', prop: 'mark_color', value: '#1641D8' })
      expect(series[0].bar_volume.width_fraction).toBe(0.4)
      series[0].bar_volume.width_fraction = 0.25
      for (const dim of ['x', 'y', 'z']) {
        expect(cold.patches).toContainEqual({ gid: `axes_0.${dim}ticks`, prop: 'fontsize', value: dim === 'z' ? depthSize : 18 })
      }
    }
    if (sample.file === 'originlab/WindVectorStick') {
      const scale = series[0].stroke_scale
      expect(scale.colorbar_title).toBe('ws (mm/s)')
      expect(scale.colorbar_style.title.fontsize).toBe(14)
      scale.colorbar_title = 'Wind speed (mm/s)'
      scale.colorbar_style.title.color = '#146473'
    }
    if (sample.file === 'originlab/TriContourNoLine') {
      series[0].contour_scale.colorbar_title = 'Measured height (mm)'
      expect(cold.chart.model.series[0].contour_scale.colorbar_style.title.fontsize).toBe(22)
    }
    if (editedMarkerSize !== undefined) {
      const leader = series.find((s: { id: string }) => s.id === 'plot1')
      expect(leader.style.markersize).toBe(12)
      leader.style.markersize = editedMarkerSize
    }
    if (sample.file === 'originlab/Gantt') {
      expect(series[0].grouped_intervals.labels_visible).toBe(true)
      series[0].grouped_intervals.labels_visible = false
    }
    if (sample.file === 'originlab/BeAfBar') {
      const leader = series.find((s: { id: string }) => s.id === 'layer3_pair_symbols1')
      const follower = series.find((s: { id: string }) => s.id === 'layer3_pair_symbols2')
      expect(leader.row_groups.symbols.fixed_shape).toBe('s')
      expect(follower.style_sources.marker).toBe(leader.id)
      leader.row_groups.symbols.fixed_shape = 'D'
    }
    if (['originlab/MatrixBubble', 'originlab/RadialBub'].includes(sample.file)) {
      const pointScale = cold.chart.model.series[0].point_scale
      const weights: number[] = cold.chart.model.dataset.columns[pointScale.size_column]
      const meanArea = weights.reduce((sum, weight) => sum + Math.max(0, weight * pointScale.diameter_factor - (pointScale.edgewidth ?? 0)) ** 2, 0) / weights.length
      expect(meanArea).toBeCloseTo(300, 3)
      series[0].point_scale.diameter_factor = pointScale.diameter_factor
      if (sample.file === 'originlab/RadialBub') {
        expect(pointScale.colors).toHaveLength(14)
        expect(pointScale.colors.slice(0, 2)).toEqual(['#240691', '#44039E'])
        series[0].point_scale.colors = pointScale.colors
      } else {
        for (const side of ['left', 'right']) {
          series[0].point_scale.colorbar_style.edges[side].color = '#12AB45'
        }
      }
    }
    if (sample.file === 'originlab/ColormapLine') {
      const scale = series[0].stroke_scale
      const reopened = cold.chart.model.series[0].stroke_scale
      expect(reopened.levels).toEqual(Array.from({ length: 73 }, (_, i) => -2 + 4 * i / 72))
      expect(reopened.colorbar_ticks).toEqual([-2, -1, 0, 2])
      expect(reopened.colorbar_decimal_places).toBe(2)
      expect(reopened.colorbar_significant_digits).toBeUndefined()
      expect(reopened.colorbar_style.minus_sign).toBe('−')
      delete scale.colorbar_significant_digits
      scale.colorbar_decimal_places = 2
      scale.colorbar_style.minus_sign = '−'
      scale.levels = reopened.levels
      scale.colorbar_ticks = reopened.colorbar_ticks
      expect(cold.patches).toContainEqual({ gid: 'axes_1.colorbar', prop: 'tick_fontsize', value: scaleSize })
      expect(cold.patches).toContainEqual({ gid: 'axes_1.colorbar', prop: 'tick_color', value: '#186A83' })
      const sign = Math.sign(scaleSize! - 12)
      expect(Math.sign(reopened.colorbar_rect[2] - scale.colorbar_rect[2])).toBe(sign)
      expect(Math.sign(reopened.colorbar_style.label_pad - scale.colorbar_style.label_pad)).toBe(sign)
      scale.colorbar_rect[2] = reopened.colorbar_rect[2]
      scale.colorbar_style.label_pad = reopened.colorbar_style.label_pad
      expect(reopened.colorbar_extend).toBe('max')
      scale.colorbar_extend = 'max'
      expect(reopened.colorbar_style.outline_color).toBe('#B33F65')
      scale.colorbar_style.outline_color = '#B33F65'
      scale.colorbar_style.outline_visible = false
    }
    if (sample.file === 'originlab/clusterscatters') {
      expect(series[0].row_groups.symbols.fixed_shape).toBe('o')
      series[0].row_groups.symbols.fixed_shape = 'D'
    } else if (sample.file === 'originlab/BoxStyle') {
      const outlier = series.find((s: { id: string }) => s.id === 'plot1_inner_outliers')
      expect(outlier.style.marker).toBe('^')
      outlier.style.marker = 'D'
    } else if (sample.file === 'originlab/Delaunay') {
      expect(series[0].connection).toBe('delaunay')
      expect(series[0].style.marker).toBe('o')
      series[0].style.marker = 'D'
    }
    if (sample.file === 'originlab/Climate') {
      series[1].style.linewidth = editedReferenceWidth
      series[2].style.linewidth = editedCoastWidth
    }
    for (const { prop, value } of sharedPen) series[0].style[prop] = value
    expect(cold.chart.model.series).toEqual(series)
    if (sample.file === 'originlab/HeatmapLabel') {
      expect(cold.chart.model.dataset.grids.grid1.labels[0][0]).toBe('SIG')
      expect(cold.chart.model.dataset.grids.grid1.labels[5][6]).toBe('added')
    }
    if (sample.file === 'originlab/3DMap') {
      const grid = cold.chart.model.dataset.grids.grid1
      expect(grid.values).toHaveLength(203)
      expect(Buffer.from(grid.values[0], 'base64').readFloatLE(0)).toBe(4175.5)
      expect(Buffer.from(grid.values[202], 'base64').readFloatLE(311 * 4)).toBe(5723.25)
    } else if (sample.file === 'originlab/Climate') {
      const grid = cold.chart.model.dataset.grids.grid1
      expect(cold.chart.model.dataset.columns[series[1].x][1]).toBe(51.25)
      expect(cold.chart.model.dataset.columns[series[2].x][2025]).toBe(142.25)
      expect(grid.encoding).toBe('float32le')
      expect(Buffer.from(grid.values[0], 'base64').readFloatLE(0)).toBe(20.25)
      expect(Buffer.from(grid.values[359], 'base64').readFloatLE(719 * 4)).toBe(Math.fround(6.1))
    } else if (sample.file === 'originlab/3DHistogram') {
      expect(cold.chart.model.dataset.columns.Mat2DBin1).toEqual(rows.flat().map(Number))
      expect(cold.chart.model.dataset.columns.Book1_A).toEqual([838, ...original.chart.model.dataset.columns.Book1_A.slice(1)])
      expect(cold.chart.model.dataset.columns.Book1_B).toEqual(original.chart.model.dataset.columns.Book1_B)
    } else if (!sample.cell) {
      expect(cold.chart.model.dataset.grids.grid1.values).toEqual(rows.map(row => row.map(v => v === 'NA' ? null : Number(v))))
      if (sample.file === 'originlab/PolarHeatmap') expect(cold.chart.model.dataset.columns['Book1_B@2'][0]).toBe('006')
      if (sample.file === 'originlab/WaferMap') expect(cold.chart.model.dataset.columns.FUNC_A[1]).toBe(9.85)
    } else {
      const { linkedColumns, row, value } = sample.cell
      const expected = structuredClone(original.chart.model.dataset.columns)
      for (const key of linkedColumns) expected[key][row] = value
      if (sample.file === 'originlab/Speedometer') expected['Book1_A@2'][0] = 'Low'
      if (sample.file === 'originlab/CorrelationNetwork' && sample.cell.column === 'ProteinConsum_D@2') {
        for (const key of ['ProteinConsum_A@2', 'ProteinConsum_B@2']) {
          expected[key] = expected[key].map((name: string) => name === 'Milk' ? value : name)
        }
      }
      if (cornerHistogram) {
        expect(cold.chart.model.column_differences).toEqual({ Book1_D: ['Book1_A', 'Book1_B'] })
        expected.Book1_D[row] = expected.Book1_A[row] - expected.Book1_B[row]
        expect(expected.Book1_D[row]).toBe(0.25)
        expect(cold.chart.model.axes[1].rotation).toBe(-45)
      }
      for (const [key, extra] of Object.entries(sample.otherCells ?? {})) expected[key][row] = extra
      if (sample.file === 'originlab/BoxNWidth') {
        expected['Book2_A@3'].length = 120
        expected['Book2_B@3'].push(8.5, 8.5, 8.5, 8.5)
      }
      if (sample.file === 'originlab/BoxHist') {
        expected.Book1_A.push(1660, 1660)
        expect(cold.chart.model.series.filter((s: { percentile_guide?: number }) => s.percentile_guide !== undefined)).toHaveLength(5)
      }
      if (sample.file === 'originlab/IShape') {
        for (const name of ['plot1_whiskers', 'plot1_extrema', 'plot1_percentiles']) expected[name] = [33, 89]
        expected.Book1_A.push(54, 54)
        expected.plot1_mean = [5204 / 95]
      }
      if (sample.file === 'penguins_box') {
        expect(expected.plot1_lower).toEqual([3350, 2850, 2850, 2850])
        expected.plot1_lower = [3350, 2501, 2501, 2501]
      }
      if (sample.file === 'originlab/gradSunburst') expected.Book1_B[13] = 'Mar'
      expect(cold.chart.model.dataset.columns).toEqual(expected)
      if (sample.file === 'originlab/MeanRef') {
        const axis = original.chart.model.axes[0]
        const delta = Number(value) - original.chart.model.dataset.columns[linkedColumns[0]][row]
        expect(meanLineRows[1] - meanLineRows[0]).toBeCloseTo(
          -delta / (6 * 512) * axis.rect[3] / (axis.ylim[1] - axis.ylim[0]), 5,
        )
      }
    }
    await page.screenshot({ path: info.outputPath('reopened.png') })
    if (sample.file === 'originlab/3DBar2Plane') {
      const other = await open(file, 'Graph2')
      expect(other.chart.model.dataset.columns.Book2_A.slice(6, 9)).toEqual([7, 8, 9.25])
      expect(other.chart.model.axes[0].spatial_major_grid.visible).toBe(true)
      expect(other.patches).toContainEqual({ gid: 'axes_0.legend', prop: 'fontsize', value: 22 })
    }
    if (sample.file === 'originlab/HeatmapGroup_Preview') {
      expect((await open(file, 'Graph2')).chart.model.dataset.grids.grid1.values[1][2]).toBe(1050)
      expect((await open(file, 'Graph6')).chart.model.dataset.grids.grid1.values[1][2]).toBe(990)
    }
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})
