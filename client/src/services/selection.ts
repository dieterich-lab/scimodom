import { Cache, GroupedCache, uniqueByKey } from '@/utils/cache'
import { HTTP } from '@/services/API'
import { type Taxa } from '@/services/taxa'
import { type AssemblyRef } from '@/services/assembly'

interface ModificationType {
  modification_id: number
  modomics_short_name: string
  rna_type: string
  rna_type_name: string
}

interface Cto extends Taxa {
  organism_id: number // may be a bad name - the database table is called 'Organism'
  cto: string
}

// an organism, or a cto, with records on an assembly
interface TaxaInAssembly extends Taxa {
  assembly: AssemblyRef
}

interface CtoInAssembly extends Cto {
  assembly: AssemblyRef
}

interface Technology {
  technology_id: number
  cls: string
  meth: string
  tech: string
}

// w/o selection_id, as served by the API, cf. toAssemblyRef
interface SelectionBase extends ModificationType, Cto, Technology {
  // the assembly the records are on
  assembly_id: number
  assembly_name: string
}

interface Selection extends SelectionBase {
  selection_id: number
}

// a selection itself is first created on dataset upload
interface ProjectSelection extends SelectionBase {
  selection_id: number | null
}

class SelectionCache extends Cache<Selection[]> {
  async getPromise(): Promise<Selection[]> {
    const response = await HTTP.get<Selection[]>('/catalogs/selections')
    return response.data
  }
}

// selections of a project, not cached
async function getProjectSelections(projectId: string): Promise<ProjectSelection[]> {
  const response = await HTTP.get<ProjectSelection[]>(`/projects/${projectId}/selections`)
  return response.data
}

function toModificationType(x: SelectionBase): ModificationType {
  return {
    modification_id: x.modification_id,
    modomics_short_name: x.modomics_short_name,
    rna_type: x.rna_type,
    rna_type_name: x.rna_type_name
  }
}

function toTaxa(x: SelectionBase): Taxa {
  return {
    taxa_id: x.taxa_id,
    domain: x.domain,
    kingdom: x.kingdom,
    taxa_name: x.taxa_name,
    taxa_short_name: x.taxa_short_name
  }
}

function toCto(x: SelectionBase): Cto {
  return {
    organism_id: x.organism_id,
    domain: x.domain,
    kingdom: x.kingdom,
    taxa_id: x.taxa_id,
    taxa_name: x.taxa_name,
    taxa_short_name: x.taxa_short_name,
    cto: x.cto
  }
}

function toAssemblyRef(x: SelectionBase): AssemblyRef {
  return { id: x.assembly_id, name: x.assembly_name }
}

function toTaxaInAssembly(x: SelectionBase): TaxaInAssembly {
  return { ...toTaxa(x), assembly: toAssemblyRef(x) }
}

function toCtoInAssembly(x: SelectionBase): CtoInAssembly {
  return { ...toCto(x), assembly: toAssemblyRef(x) }
}

function toTechnology(x: SelectionBase): Technology {
  return {
    technology_id: x.technology_id,
    cls: x.cls,
    meth: x.meth,
    tech: x.tech
  }
}

const selectionsCache = new SelectionCache()

const modificationTypeSelectionCache: GroupedCache<ModificationType, Selection, number> =
  new GroupedCache(selectionsCache, (x) => x.modification_id, toModificationType)

// organisms with records, one per assembly
const taxaInAssemblySelectionCache: GroupedCache<TaxaInAssembly, Selection, number> =
  new GroupedCache(selectionsCache, (x) => x.assembly_id, toTaxaInAssembly)

// NOTE: an empty list is a valid choice (no selections)
async function resolveSelections(
  selections?: readonly SelectionBase[]
): Promise<readonly SelectionBase[]> {
  return selections ?? (await selectionsCache.getData())
}

async function getSelectionsByIds(
  modificationId: number,
  organismId: number,
  technologyIds: number[],
  assemblyId: number
): Promise<Selection[]> {
  return (await selectionsCache.getData()).filter(
    (x) =>
      x.modification_id === modificationId &&
      x.organism_id === organismId &&
      x.assembly_id === assemblyId &&
      technologyIds.includes(x.technology_id)
  )
}

async function getSelectionsByAssemblyId(assemblyId: number): Promise<Selection[]> {
  return getSelectionsInAssembly(await selectionsCache.getData(), assemblyId)
}

// These functions group the selections they are given (e.g. those of a project) and do not
// use the grouped caches above, which are built from all selections only. The grouping is
// recomputed on each call, which is cheap for the number of selections (cf. resolveSelections).

function getModificationTypes(selections: readonly SelectionBase[]): ModificationType[] {
  return uniqueByKey(selections, (x) => x.modification_id, toModificationType)
}

function getModificationTypesByRnaType(
  selections: readonly SelectionBase[],
  rnaType: string
): ModificationType[] {
  return getModificationTypes(selections).filter((x) => x.rna_type === rnaType)
}

// the same organism on two assemblies is two choices
function getCtosInAssembly(selections: readonly SelectionBase[]): CtoInAssembly[] {
  return uniqueByKey(selections, (x) => `${x.organism_id}:${x.assembly_id}`, toCtoInAssembly)
}

function getCtosInAssemblyByModificationIds(
  selections: readonly SelectionBase[],
  modificationIds: number[]
): CtoInAssembly[] {
  return getCtosInAssembly(selections.filter((x) => modificationIds.includes(x.modification_id)))
}

function getSelectionsInAssembly<T extends SelectionBase>(
  selections: readonly T[],
  assemblyId: number
): T[] {
  return selections.filter((x) => x.assembly_id === assemblyId)
}

function getTechnologies(selections: readonly SelectionBase[]): Technology[] {
  return uniqueByKey(selections, (x) => x.technology_id, toTechnology)
}

// on an assembly, if given (any assembly otherwise)
function getTechnologiesByModificationIdsAndOrganismId(
  selections: readonly SelectionBase[],
  modificationIds: number[],
  organismId: number,
  assemblyId?: number
): Technology[] {
  const technologyIds = new Set<number>()
  for (const item of selections) {
    if (
      modificationIds.includes(item.modification_id) &&
      item.organism_id === organismId &&
      (assemblyId === undefined || item.assembly_id === assemblyId)
    ) {
      technologyIds.add(item.technology_id)
    }
  }
  return getTechnologies(selections).filter((x) => technologyIds.has(x.technology_id))
}

export {
  type TaxaInAssembly,
  type CtoInAssembly,
  type Selection,
  type ProjectSelection,
  type SelectionBase,
  type ModificationType,
  type Cto,
  type Technology,
  selectionsCache,
  modificationTypeSelectionCache,
  taxaInAssemblySelectionCache,
  resolveSelections,
  getProjectSelections,
  getModificationTypesByRnaType,
  getCtosInAssembly,
  getCtosInAssemblyByModificationIds,
  getSelectionsInAssembly,
  getTechnologiesByModificationIdsAndOrganismId,
  getSelectionsByAssemblyId,
  getSelectionsByIds
}
