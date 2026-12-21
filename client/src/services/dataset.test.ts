import { test, expect, vi, beforeEach } from 'vitest'
import {
  allDatasetsCache,
  allDatasetsByIdCache,
  myDatasetsCache,
  getDatasetsByAssemblyId,
  mayChangeDataset,
  getDatasetCount,
  type Dataset
} from '@/services/dataset'
import { HTTP, HTTPAuth, handleRequestWithErrorReporting } from '@/services/API'
import { type DialogStateStore } from '@/stores/DialogState'
import { type AxiosResponse } from 'axios'

vi.mock('@/services/API', () => ({
  HTTP: { get: vi.fn().mockResolvedValue({} as AxiosResponse) },
  HTTPAuth: { get: vi.fn().mockResolvedValue({} as AxiosResponse) },
  handleRequestWithErrorReporting: vi.fn()
}))

const mockedGet = vi.mocked(HTTP.get)
const mockedSecureGet = vi.mocked(HTTPAuth.get)
const mockedHandle = vi.mocked(handleRequestWithErrorReporting)
const dialogState = {} as DialogStateStore

beforeEach(() => {
  mockedGet.mockClear()
  mockedSecureGet.mockClear()
  mockedHandle.mockReset()
})

const dataset: Dataset[] = [
  {
    project_id: 'p1',
    dataset_id: 'd1',
    dataset_title: 'Dataset 1',
    modification_type: 'RNA',
    sequencing_platform: null,
    basecalling: null,
    bioinformatics_workflow: null,
    experiment: null,
    external_source: null,
    rna_type: 'WTS',
    modifications: 'm6A',
    tech: 'GLORI',
    taxa_short_name: 'H. sapiens',
    taxa_id: 9606,
    cto: 'HeLa',
    assembly_id: 1,
    assembly_name: 'GRCh38'
  },
  {
    project_id: 'p1',
    dataset_id: 'd2',
    dataset_title: 'Dataset 2',
    modification_type: 'RNA',
    sequencing_platform: 'Illumina',
    basecalling: 'guppy',
    bioinformatics_workflow: 'nf-core',
    experiment: 'exp',
    external_source: null,
    rna_type: 'WTS',
    modifications: 'm6A',
    tech: 'xPore',
    taxa_short_name: 'H. sapiens',
    taxa_id: 9606,
    cto: 'HEK293T',
    assembly_id: 3,
    assembly_name: 'GRCh37'
  },
  {
    project_id: 'p2',
    dataset_id: 'd3',
    dataset_title: 'Dataset 3',
    modification_type: 'RNA',
    sequencing_platform: null,
    basecalling: null,
    bioinformatics_workflow: null,
    experiment: null,
    external_source: null,
    rna_type: 'RNA',
    modifications: 'm5C',
    tech: 'UBS-seq',
    taxa_short_name: 'M. musculus',
    taxa_id: 10090,
    cto: 'mESC',
    assembly_id: 2,
    assembly_name: 'GRCm39'
  }
]

function mockGet(data: unknown): void {
  mockedGet.mockResolvedValueOnce({ data } as AxiosResponse)
}

function mockSecureGet(data: unknown): void {
  mockedSecureGet.mockResolvedValueOnce({ data } as AxiosResponse)
}

// Tests the exported instances, not their classes, cf. e.g. selection.test.ts
// The first test fetches, the others use the cache

test('allDatasetsCache fetches /datasets', async () => {
  mockGet(dataset)

  const result = await allDatasetsCache.getData()

  expect(mockedGet).toHaveBeenCalledWith('/datasets')
  expect(result).toEqual(dataset)
})

test('myDatasetsCache fetches /users/me/datasets', async () => {
  mockSecureGet(dataset)

  const result = await myDatasetsCache.getData()

  expect(mockedSecureGet).toHaveBeenCalledWith('/users/me/datasets')
  expect(mockedGet).not.toHaveBeenCalled()
  expect(result).toEqual(dataset)
})

test('allDatasetsByIdCache', async () => {
  mockGet(dataset)

  const map = await allDatasetsByIdCache.getData(true)

  expect([...map.keys()].sort()).toEqual(['d1', 'd2', 'd3'])
})

// this returns an empty array when no match
test('getDatasetsByAssemblyId', async () => {
  mockGet(dataset)

  // two human datasets, on different assemblies
  const grch38 = await getDatasetsByAssemblyId(1)
  const grch37 = await getDatasetsByAssemblyId(3)

  expect(grch38.map((d) => d.dataset_id)).toEqual(['d1'])
  expect(grch37.map((d) => d.dataset_id)).toEqual(['d2'])
})

test.each([
  { write_access: true, expected: true },
  { write_access: false, expected: false }
])(
  'mayChangeDataset returns $expected when write_access is $write_access',
  async ({ write_access, expected }) => {
    mockedHandle.mockResolvedValueOnce({ write_access })

    const result = await mayChangeDataset('d1', dialogState)

    expect(mockedSecureGet).toHaveBeenCalledWith('/users/me/datasets/d1/permissions')
    expect(mockedHandle).toHaveBeenCalledWith(
      expect.any(Promise),
      "Failed to load dataset 'd1' permission for user",
      dialogState
    )
    expect(result).toBe(expected)
  }
)

test('mayChangeDataset does not swallow failures', async () => {
  const error = new Error()
  mockedHandle.mockRejectedValueOnce(error)

  await expect(mayChangeDataset('d1', dialogState)).rejects.toBe(error)
})

test('getDatasetCount', async () => {
  const expectedResponse = { count: 1 }
  mockedHandle.mockResolvedValueOnce(expectedResponse)

  const response = await getDatasetCount(dialogState)

  expect(mockedHandle).toHaveBeenCalledWith(
    expect.anything(),
    'Failed to load dataset count',
    dialogState
  )
  expect(mockedGet).toHaveBeenCalledWith('/datasets/count')
  expect(response).toBe(expectedResponse)
})

test('getDatasetCount does not swallow failures', async () => {
  const error = new Error()
  mockedHandle.mockRejectedValueOnce(error)

  await expect(getDatasetCount(dialogState)).rejects.toBe(error)
})
