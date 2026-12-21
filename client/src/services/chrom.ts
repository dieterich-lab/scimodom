import { type DialogStateStore } from '@/stores/DialogState'
import { handleRequestWithErrorReporting, HTTP } from '@/services/API'

interface Chrom {
  chrom: string
  size: number
}

async function getChroms(assemblyName: string, dialogState: DialogStateStore): Promise<Chrom[]> {
  return await handleRequestWithErrorReporting(
    HTTP.get<Chrom[]>('/catalogs/chromosomes', { params: { assembly: assemblyName } }),
    `Failed to load Chrom: ${assemblyName}`,
    dialogState
  )
}

export { type Chrom, getChroms }
