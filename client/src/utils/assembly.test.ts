import { test, expect } from 'vitest'
import { formatCtoInAssembly, formatTaxaInAssembly } from '@/utils/assembly'

const ASSEMBLY = { id: 1, name: 'GRCh38' }

test('formatTaxaInAssembly', () => {
  expect(formatTaxaInAssembly({ taxa_short_name: 'H. sapiens', assembly: ASSEMBLY })).toBe(
    'H. sapiens (GRCh38)'
  )
})

test('formatCtoInAssembly', () => {
  expect(
    formatCtoInAssembly({ cto: 'HeLa', taxa_short_name: 'H. sapiens', assembly: ASSEMBLY })
  ).toBe('HeLa · H. sapiens (GRCh38)')
})
