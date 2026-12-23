import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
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
  {
    file: 'originlab/EnergyDiagram', field: 'data-chart-data', title: 'energy level labels bound to their worksheet rows',
    cell: { column: 'Book1_D@2', row: 1, value: 'Intermediate', linkedColumns: ['Book1_D@2'] },
  },
  {
    file: 'originlab/Ternary0at1node', field: 'data-chart-data', title: 'ternary scatter with three worksheet components',
    depthHeader: { column: 'Book1_C', field: 'label', before: '', after: 'Carbon', count: 7 },
    cell: { column: 'Book1_C', row: 2, value: 0.51, linkedColumns: ['Book1_C'] },
  },
  {
    file: 'originlab/Gantt', field: 'data-chart-data', title: 'task names and floating intervals in a grouped schedule',
    cell: { column: 'Book1_B', row: 0, value: 'Edited item', linkedColumns: ['Book1_B'] },
  },
])) test(title, run)
