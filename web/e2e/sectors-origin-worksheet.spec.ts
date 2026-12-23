import { test } from './fixtures'
import { originWorksheets } from './origin-worksheet'

for (const { title, run } of originWorksheets([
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
    file: 'originlab/RadialBub', field: 'data-chart-data', title: 'radial bubbles linked to spokes, rings and the source matrix',
    cell: { column: 'Book1_C@2', row: 0, value: 91, linkedColumns: ['Book1_C@2'] },
  },
])) test(title, run)
