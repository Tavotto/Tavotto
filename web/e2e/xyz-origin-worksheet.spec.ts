import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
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
])) test(title, run)
