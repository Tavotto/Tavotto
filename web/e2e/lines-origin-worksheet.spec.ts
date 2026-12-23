import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  {
    file: 'originlab/LogLog', field: 'data-chart-data', title: 'a missing X cell shared by three logarithmic curves',
    cell: { column: 'Book1_A', row: 24, value: '', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/ColormapLine', field: 'data-chart-data', title: 'line segments coloured from a third worksheet column',
    cell: { column: 'Book1_C', row: 100, value: 0.95, linkedColumns: ['Book1_C'] },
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
    file: 'originlab/gLineSymbol', field: 'data-chart-data', title: 'worksheet groups controlling lines, symbols and legend entries',
    cell: { column: 'Book1_C', row: 4, value: 'Extra group', linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/gLine', field: 'data-chart-data', title: 'worksheet groups controlling lines and legend entries',
    cell: { column: 'Book1_C', row: 4, value: 'Extra group', linkedColumns: ['Book1_C'] },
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
    file: 'originlab/pColormapLine', field: 'data-chart-data', title: 'polar line with radius-bound colours',
    cell: { column: 'Book1_B', row: 90, value: 28, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/Schoeller', field: 'data-chart-data', title: 'worksheet-linked well profiles',
    cell: { column: 'Book1_A', row: 4, value: 'P-05α', linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/ScaSmoLines', field: 'data-chart-data', title: 'smoothed lines sharing worksheet observations',
    cell: { column: 'Book1_B', row: 4, value: 1.4, linkedColumns: ['Book1_B'] },
  },
  {
    file: 'originlab/XPSArea', field: 'data-chart-data', title: 'one background sample shared by eight XPS peak areas',
    cell: { column: 'Book1_D', row: 399, value: 18258.4, linkedColumns: ['Book1_D'] },
  },
  {
    file: 'originlab/XOffsetSym', field: 'data-chart-data', title: 'a measured uncertainty on offset scatter symbols',
    cell: { column: 'Book1_E', row: 2, value: 3.45, linkedColumns: ['Book1_E'] },
  },
])) test(title, run)
