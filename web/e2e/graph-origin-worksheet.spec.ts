import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
  {
    file: 'originlab/EnergyDiagram', field: 'data-chart-data', title: 'energy level labels bound to their worksheet rows',
    cell: { column: 'Book1_D@2', row: 1, value: 'Intermediate', linkedColumns: ['Book1_D@2'] },
  },
  {
    file: 'originlab/Gantt', field: 'data-chart-data', title: 'task names and floating intervals in a grouped schedule',
    cell: { column: 'Book1_B', row: 0, value: 'Edited item', linkedColumns: ['Book1_B'] },
  },
])) test(title, run)
