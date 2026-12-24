import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  { file: 'originlab/3DMap', graphPage: 'Image1', field: 'data-chart-grid-cell', title: 'two elevations of a native image window' },
  { file: 'originlab/3DMap', graphPage: 'Graph1', field: 'data-chart-grid-cell', title: 'two elevations bound to the mapped 3D surface' },
  { file: 'originlab/Climate', field: 'data-chart-grid-cell', title: 'a missing temperature and the last cell of a 360 by 720 matrix' },
  {
    file: 'originlab/3DHistogram', field: 'data-chart-grid', title: 'a count matrix and its original pair of observation columns',
  },
  {
    file: 'originlab/TriContourNoLine', field: 'data-chart-data', title: 'XYZ contours recalculated from their worksheet',
    cell: { column: 'Book1_A', row: 4996, value: 5.447, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/MatrixBubble', field: 'data-chart-data', title: 'categorical bubbles sized and coloured by the worksheet',
    cell: { column: 'Book2_C@2', row: 0, value: 70, linkedColumns: ['Book2_C@2'] },
  },
  { file: 'originlab/PolarHeatmap', field: 'data-chart-grid', title: 'annular matrix cells and angular worksheet labels' },
  { file: 'originlab/HeatmapLabel', field: 'data-chart-grid', title: 'measurements and independently bound heatmap cell labels' },
  { file: 'originlab/triHeatmap', field: 'data-chart-grid', title: 'visible and hidden data in a triangle heatmap' },
  { file: 'originlab/WaferMap', field: 'data-chart-grid', title: 'missing wafer dies and their worksheet boundary' },
  { file: 'flights', field: 'data-chart-grid', title: 'two opposite cells of a matrix heatmap' },
  { file: 'originlab/HeatmapGroup_Preview', graphPage: 'Graph4', field: 'data-chart-grid', title: 'one worksheet cell referenced by five graph pages' },
  {
    file: 'originlab/HeatmapGroup', field: 'data-chart-data', title: 'a worksheet row label on a grouped heatmap',
    cell: { column: 'Book1_A', row: 0, value: 'sample A', linkedColumns: ['Book1_A'] },
  },
])) test(title, run)
