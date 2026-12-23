import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  {
    file: 'originlab/CornerHist', field: 'data-chart-data', title: 'paired measurements feeding the rotated grouped histogram',
    cell: { column: 'Book1_A', row: 0, value: 2.2729083707116, linkedColumns: ['Book1_A'] },
  },
  {
    file: 'originlab/CornerHist-stored-counts', field: 'data-chart-data', title: 'paired measurements replacing saved histogram counts',
    cell: { column: 'Book1_A', row: 0, value: 2.2729083707116, linkedColumns: ['Book1_A'] },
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
    file: 'originlab/DistributionArea', field: 'data-chart-data', title: 'peak-normalized distributions bound to worksheet observations',
    cell: { column: 'Book125_A', row: 1, value: 17.4, linkedColumns: ['Book125_A'] },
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
    file: 'originlab/MeanConnBox', field: 'data-chart-data', title: 'six connected worksheet means and their quartile boxes',
    cell: { column: 'Book1_B', row: 0, value: 190, linkedColumns: ['Book1_B'] },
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
    file: 'originlab/MeanRef', field: 'data-chart-data', title: 'six spectra with individually styled markers',
    cell: { column: 'Book2_C', row: 2, value: 1234, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'originlab/RngLabelsHisto', field: 'data-chart-data', title: 'histogram with literal range labels',
    cell: { column: 'Book1_A@2', row: 1, value: '粒径≤18', linkedColumns: ['Book1_A@2'] },
  },
  {
    file: 'originlab/VarHist', field: 'data-chart-data', title: 'histogram with worksheet-bound bin widths',
    cell: { column: 'Book1_F@2', row: 0, value: 3, linkedColumns: ['Book1_F@2'] },
  },
])) test(title, run)
