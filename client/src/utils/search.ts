import {
  type Selection,
  type ModificationType,
  type Technology,
  type TaxaInAssembly,
  type CtoInAssembly
} from '@/services/selection'
import type { Chrom } from '@/services/chrom'

type SearchBy = 'Modification' | 'Gene/Chrom'
interface PrimarySearchParameters {
  selections: Selection[]
  // records are searched on its assembly
  taxa: TaxaInAssembly
  cto?: CtoInAssembly
  modificationType?: ModificationType
  technologies?: Technology[]
  rna_type: 'WTS' // Will this be variable at some point???
}
interface SecondarySearchParameters {
  searchBy: SearchBy
  gene?: string
  biotypes?: string[]
  features?: string[]
  chrom?: Chrom
  chromStart?: number
  chromEnd?: number
}

interface SearchParameters extends PrimarySearchParameters, SecondarySearchParameters {
  state: 'complete'
}

interface DummySearchParameters extends SecondarySearchParameters {
  state: 'incomplete'
}

function isSearchParameter(
  x: SearchParameters | DummySearchParameters | undefined | null
): x is SearchParameters {
  return x?.state === 'complete'
}

export {
  type PrimarySearchParameters,
  type SecondarySearchParameters,
  type SearchBy,
  type SearchParameters,
  type DummySearchParameters,
  isSearchParameter
}
