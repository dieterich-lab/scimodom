import { test, expect, vi, beforeEach } from 'vitest'
import { getChroms } from '@/services/chrom'
import { handleRequestWithErrorReporting, HTTP } from '@/services/API'
import { type DialogStateStore } from '@/stores/DialogState'
import { type AxiosResponse } from 'axios'

vi.mock('@/services/API', () => ({
  HTTP: { get: vi.fn().mockResolvedValue({} as AxiosResponse) },
  handleRequestWithErrorReporting: vi.fn()
}))

const mockedGet = vi.mocked(HTTP.get)
const mockedHandle = vi.mocked(handleRequestWithErrorReporting)
const dialogState = {} as DialogStateStore

beforeEach(() => {
  mockedGet.mockClear()
  mockedHandle.mockReset()
})

test('getChroms calls /catalogs/chromosomes and returns the array', async () => {
  const expected = [{ chrom: 1, size: 1 }]
  mockedHandle.mockResolvedValueOnce(expected)

  const result = await getChroms('GRCh38', dialogState)

  expect(mockedGet).toHaveBeenCalledWith('/catalogs/chromosomes', {
    params: { assembly: 'GRCh38' }
  })
  expect(mockedHandle).toHaveBeenCalledWith(
    expect.anything(),
    'Failed to load Chrom: GRCh38',
    dialogState
  )
  expect(result).toEqual(expected)
})

test('getChroms does not swallow failures', async () => {
  const error = new Error()
  mockedHandle.mockRejectedValueOnce(error)

  await expect(getChroms('GRCh38', dialogState)).rejects.toBe(error)
})
