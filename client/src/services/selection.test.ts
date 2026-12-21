import { test, expect, vi, beforeEach } from 'vitest'
import {
  selectionsCache,
  modificationTypeSelectionCache,
  getSelectionsByIds,
  getSelectionsByAssemblyId,
  getModificationTypesByRnaType,
  getCtosInAssembly,
  getCtosInAssemblyByModificationIds,
  getSelectionsInAssembly,
  taxaInAssemblySelectionCache,
  getTechnologiesByModificationIdsAndOrganismId,
  resolveSelections,
  getProjectSelections,
  type Selection,
  type ProjectSelection
} from '@/services/selection'
import { HTTP } from '@/services/API'
import { type AxiosResponse } from 'axios'

vi.mock('@/services/API', () => ({
  HTTP: { get: vi.fn().mockResolvedValue({} as AxiosResponse) }
}))

const mockedGet = vi.mocked(HTTP.get)

beforeEach(() => {
  mockedGet.mockReset()
})

const selection: Selection[] = [
  {
    selection_id: 1,
    assembly_id: 1,
    assembly_name: 'GRCh38',
    modification_id: 5,
    modomics_short_name: 'm6A',
    rna_type: 'WTS',
    rna_type_name: 'whole transcriptome',
    organism_id: 1,
    cto: 'HeLa',
    taxa_id: 9606,
    taxa_name: 'Homo sapiens',
    taxa_short_name: 'H. sapiens',
    domain: 'Eukaryota',
    kingdom: 'Animalia',
    technology_id: 1,
    cls: 'c1',
    meth: 'm1',
    tech: 't1'
  },
  {
    selection_id: 2,
    assembly_id: 3,
    assembly_name: 'GRCh37',
    modification_id: 6,
    modomics_short_name: 'm5C',
    rna_type: 'WTS',
    rna_type_name: 'whole transcriptome',
    organism_id: 2,
    cto: 'HEK293T',
    taxa_id: 9606,
    taxa_name: 'Homo sapiens',
    taxa_short_name: 'H. sapiens',
    domain: 'Eukaryota',
    kingdom: 'Animalia',
    technology_id: 2,
    cls: 'c2',
    meth: 'm2',
    tech: 't2'
  },
  {
    selection_id: 3,
    assembly_id: 2,
    assembly_name: 'GRCm39',
    modification_id: 5,
    modomics_short_name: 'm6A',
    rna_type: 'RNA',
    rna_type_name: 'whole transcriptome',
    organism_id: 3,
    cto: 'Heart',
    taxa_id: 10090,
    taxa_name: 'Mus musculus',
    taxa_short_name: 'M. musculus',
    domain: 'Eukaryota',
    kingdom: 'Animalia',
    technology_id: 3,
    cls: 'c3',
    meth: 'm3',
    tech: 't3'
  },
  {
    selection_id: 4,
    assembly_id: 2,
    assembly_name: 'GRCm39',
    modification_id: 7,
    modomics_short_name: 'm1A',
    rna_type: 'RNA',
    rna_type_name: 'whole transcriptome',
    organism_id: 3,
    cto: 'Heart',
    taxa_id: 10090,
    taxa_name: 'Mus musculus',
    taxa_short_name: 'M. musculus',
    domain: 'Eukaryota',
    kingdom: 'Animalia',
    technology_id: 4,
    cls: 'c4',
    meth: 'm4',
    tech: 't4'
  },
  // HeLa again, with records on another assembly
  {
    selection_id: 5,
    assembly_id: 3,
    assembly_name: 'GRCh37',
    modification_id: 5,
    modomics_short_name: 'm6A',
    rna_type: 'WTS',
    rna_type_name: 'whole transcriptome',
    organism_id: 1,
    cto: 'HeLa',
    taxa_id: 9606,
    taxa_name: 'Homo sapiens',
    taxa_short_name: 'H. sapiens',
    domain: 'Eukaryota',
    kingdom: 'Animalia',
    technology_id: 1,
    cls: 'c1',
    meth: 'm1',
    tech: 't1'
  }
]

function mockResponse(data: unknown): void {
  mockedGet.mockResolvedValueOnce({ data } as AxiosResponse)
}

// It does not matter whether a test triggers the fetch or reads the cache,
// as long as e.g. we do not assert mockedGet.toHaveBeenCalledTimes, etc.
// In such case the order may matter, unless we reset the cache or
// refactor selection.ts to inject it.

test('getPromise calls /catalogs/selections and returns the response', async () => {
  mockResponse(selection)

  const result = await selectionsCache.getPromise()

  expect(mockedGet).toHaveBeenCalledWith('/catalogs/selections')
  expect(result).toEqual(selection)
})

test('getPromise does not swallow failures', async () => {
  const error = new Error()
  mockedGet.mockRejectedValueOnce(error)

  await expect(selectionsCache.getPromise()).rejects.toBe(error)
})

test('getPromise propagates error on failure', async () => {
  const error = new Error()
  mockedGet.mockRejectedValueOnce(error)

  await expect(selectionsCache.getPromise()).rejects.toBe(error)
})

test('getCtosInAssembly (all selections)', async () => {
  mockResponse(selection)

  const ctos = getCtosInAssembly(await resolveSelections())

  // a cto per organism and assembly
  expect(ctos.map((c) => [c.organism_id, c.assembly.name])).toEqual([
    [1, 'GRCh38'],
    [2, 'GRCh37'],
    [3, 'GRCm39'],
    [1, 'GRCh37']
  ])
})

test('getCtosInAssemblyByModificationIds', async () => {
  mockResponse(selection)

  const ctos = getCtosInAssemblyByModificationIds(await selectionsCache.getData(), [5, 7])

  // a cto per organism and assembly
  expect(ctos.map((c) => [c.organism_id, c.assembly])).toEqual([
    [1, { id: 1, name: 'GRCh38' }],
    [3, { id: 2, name: 'GRCm39' }],
    [1, { id: 3, name: 'GRCh37' }]
  ])
  expect(getCtosInAssemblyByModificationIds(await selectionsCache.getData(), [])).toEqual([])
})

test('taxaInAssemblySelectionCache', async () => {
  mockResponse(selection)

  const taxa = await taxaInAssemblySelectionCache.getData(true)

  // an organism per assembly
  expect(taxa.map((t) => [t.taxa_id, t.assembly.name])).toEqual([
    [9606, 'GRCh38'],
    [9606, 'GRCh37'],
    [10090, 'GRCm39']
  ])
})

test('getTechnologiesByModificationIdsAndOrganismId (all selections)', async () => {
  mockResponse(selection)

  const available = await resolveSelections()
  const techs = getTechnologiesByModificationIdsAndOrganismId(available, [5, 7], 1)
  expect(techs.map((t) => t.technology_id)).toEqual([1])
})

test('getTechnologiesByModificationIdsAndOrganismId on an assembly', async () => {
  mockResponse(selection)

  const available = await resolveSelections()
  // organism 1 has technology 1 on GRCh38 (1) and GRCh37 (3), none on 2
  const ids = (assemblyId: number) =>
    getTechnologiesByModificationIdsAndOrganismId(available, [5], 1, assemblyId).map(
      (t) => t.technology_id
    )
  expect(ids(1)).toEqual([1])
  expect(ids(3)).toEqual([1])
  expect(ids(2)).toEqual([])
})

test('getSelectionsByIds', async () => {
  mockResponse(selection)

  const result = await getSelectionsByIds(5, 3, [3, 4], 2)

  expect(result).toHaveLength(1)
  expect(result[0].selection_id).toBe(3)
  // same modification, organism, and technology on two assemblies
  expect((await getSelectionsByIds(5, 1, [1], 3)).map((s) => s.selection_id)).toEqual([5])
})

test('getSelectionsByAssemblyId', async () => {
  mockResponse(selection)

  const grch37 = await getSelectionsByAssemblyId(3)

  expect(grch37.map((s) => s.selection_id).sort()).toEqual([2, 5])
})

test('getModificationTypesByRnaType (all selections)', async () => {
  mockResponse(selection)

  const mods = getModificationTypesByRnaType(await resolveSelections(), 'WTS')

  expect(mods).toHaveLength(2)
  expect(mods.map((m) => m.modification_id).sort()).toEqual([5, 6])
})

// selections of a project
function toProjectSelection(x: Selection, withSelection: boolean): ProjectSelection {
  return { ...x, selection_id: withSelection ? x.selection_id : null }
}

const projectSelections: ProjectSelection[] = [
  toProjectSelection(selection[0], false),
  toProjectSelection(selection[3], true)
]

test('selection functions only use the given selections', () => {
  expect(
    getModificationTypesByRnaType(projectSelections, 'WTS').map((m) => m.modification_id)
  ).toEqual([5])
  expect(
    getModificationTypesByRnaType(projectSelections, 'RNA').map((m) => m.modification_id)
  ).toEqual([7])
  expect(getCtosInAssembly(projectSelections).map((c) => c.organism_id)).toEqual([1, 3])
  expect(
    getCtosInAssemblyByModificationIds(projectSelections, [5]).map((c) => c.organism_id)
  ).toEqual([1])
  expect(getCtosInAssemblyByModificationIds(projectSelections, [])).toEqual([])
  expect(getSelectionsInAssembly(projectSelections, 2)).toEqual([projectSelections[1]])
  expect(getSelectionsInAssembly(projectSelections, 3)).toEqual([])
  expect(
    getTechnologiesByModificationIdsAndOrganismId(projectSelections, [5], 1).map(
      (t) => t.technology_id
    )
  ).toEqual([1])
  expect(getTechnologiesByModificationIdsAndOrganismId(projectSelections, [5], 3)).toEqual([])
})

test('resolveSelections uses the given selections, even if empty', async () => {
  mockResponse(selection)

  expect(await resolveSelections(projectSelections)).toBe(projectSelections)
  expect(await resolveSelections([])).toEqual([])
  expect(mockedGet).not.toHaveBeenCalled()
  expect(await resolveSelections()).toEqual(selection)
})

test('getProjectSelections', async () => {
  mockedGet.mockResolvedValueOnce({ data: projectSelections } as AxiosResponse)

  const data = await getProjectSelections('12345678')

  expect(mockedGet).toHaveBeenCalledWith('/projects/12345678/selections')
  expect(data).toEqual(projectSelections)
  expect(data[0].selection_id).toBeNull()
})
