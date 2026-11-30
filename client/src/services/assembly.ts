import { type DialogStateStore } from '@/stores/DialogState'
import { handleRequestWithErrorReporting, HTTP } from '@/services/API'

interface AssemblySource {
  provider: string
  release: number
  archive: string | null
}

interface Assembly {
  id: number
  name: string
  alt_name: string | null
  taxa_id: number
  taxa_name: string
  current: boolean
  source: AssemblySource | null
}

async function getAssembliesByTaxaId(
  taxaId: number,
  dialogState: DialogStateStore
): Promise<Assembly[]> {
  return await handleRequestWithErrorReporting(
    HTTP.get<Assembly[]>('/catalogs/assemblies', { params: { taxaId } }),
    `Failed to load Assembly: ${taxaId}`,
    dialogState
  )
}

export { type Assembly, type AssemblySource, getAssembliesByTaxaId }
