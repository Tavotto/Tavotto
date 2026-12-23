import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  {
    file: 'tips', field: 'data-chart-data', title: 'numeric columns with attached errors',
    cell: { column: 'Book2_C', row: 0, value: 0.84, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'originlab/MeanRef', field: 'data-chart-data', title: 'six spectra with individually styled markers',
    cell: { column: 'Book2_C', row: 2, value: 1234, linkedColumns: ['Book2_C'] },
  },
  {
    file: 'originlab/RngLabelsHisto', field: 'data-chart-data', title: 'histogram with literal range labels',
    cell: { column: 'Book1_A@2', row: 1, value: '粒径≤18', linkedColumns: ['Book1_A@2'] },
  },
])) test(title, run)
