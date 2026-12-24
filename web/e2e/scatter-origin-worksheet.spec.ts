import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  {
    file: 'originlab/clusterellipse', field: 'data-chart-data', title: 'group prediction ellipses following scatter observations',
    cell: { column: 'Book1_A', row: 0, value: -1.4, linkedColumns: ['Book1_A'] },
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
    file: 'originlab/Delaunay', markerGid: 'axes_0.lines_0', field: 'data-chart-data', title: 'a Delaunay mesh following its editable XY observations',
    cell: { column: 'Book1_B', row: 44, value: 17.25, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/clusterscatters', markerGid: 'axes_0.lines_1', field: 'data-chart-data', title: 'scatter colours from numeric worksheet groups',
    cell: { column: 'Book1_C', row: 0, value: 3, linkedColumns: ['Book1_C'] },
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
    file: 'originlab/WindVectorStick', field: 'data-chart-data', title: 'wind vectors linked to worksheet directions and magnitudes',
    cell: { column: 'Book4_C@2', row: 9, value: 90, linkedColumns: ['Book4_C@2'] },
  },
  {
    file: 'originlab/arrow', field: 'data-chart-data', title: 'row arrows with two worksheet endpoints',
    cell: { column: 'Book1_C', row: 0, value: 32772, linkedColumns: ['Book1_C'] },
  },
])) test(title, run)
