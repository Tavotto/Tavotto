import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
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
    file: 'originlab/multiBridge', field: 'data-chart-data', title: 'a cumulative bridge row moved to another panel',
    cell: { column: 'Book1_B@3', row: 2, value: 'G2', linkedColumns: ['Book1_B@3'] },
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
    file: 'originlab/PosNegBar', field: 'data-chart-data', title: 'signed columns following a changed worksheet value',
    cell: { column: 'Book1_B', row: 0, value: 1.65, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/gradbars', field: 'data-chart-data', title: 'horizontal gradient bars following a changed worksheet maximum',
    cell: { column: 'Book1_B', row: 3, value: 750, linkedColumns: ['Book1_B'] },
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
    file: 'originlab/ColumnLine', field: 'data-chart-data', title: 'grouped columns with connected markers and errors',
    cell: { column: 'Book1_A', row: 2, value: 'Week1', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/BarStyle', field: 'data-chart-data', title: 'grouped columns with worksheet row labels',
    cell: { column: 'Book1_A', row: 1, value: '001', linkedColumns: ['Book1_A'] },
    depthHeader: { column: 'Book1_B', field: 'unit', before: '', after: 'N', count: 6 },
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
    file: 'originlab/gpyramid', field: 'data-chart-data', title: 'a shared group column in two pyramid panels',
    cell: { column: 'Book1_B@2', row: 2, value: 'G1', linkedColumns: ['Book1_B@2'] },
  },
  {
    file: 'originlab/StackedColMultiP', graphPage: 'Graph2', field: 'data-chart-data', title: 'a missing stack segment at its original worksheet row',
    cell: { column: 'Book1_D@2', row: 1, value: 0.2, linkedColumns: ['Book1_D@2'] },
  },
])) test(title, run)
