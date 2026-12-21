import { type Bed6Record, type EufRecord, type Strand } from '@/utils/bed6'
import type { DialogStateStore } from '@/stores/DialogState'
import { getApiUrl, handleRequestWithErrorReporting, HTTP } from '@/services/API'
import type { DataTableSortMeta } from 'primevue/datatable'
import { formatPrimvueSortMetas } from '@/utils/primevue'
import type { SearchParameters } from '@/utils/search'

interface Modification {
  data_id: number
  chrom: string
  start: number
  end: number
  name: string
  score: number
  strand: Strand
  coverage: number
  frequency: number
  dataset_id: string
  feature: string | null
  gene_id: string | null
  gene_name: string | null
  gene_biotype: string | null
  reference_id: number
  tech: string
  taxa_id: number
  // the assembly the record is on
  assembly_name: string
  cto: string
}

interface ModificationRequest {
  modification?: number
  organism?: number
  technology?: number[]
  rnaType?: string
  assembly: string
  geneName?: string
  biotypes?: string[]
  features?: string[]
  chrom?: string
  chromStart?: number
  chromEnd?: number
  offset?: number
  limit?: number
  multiSort?: string[]
}

interface ModificationResponse {
  records: Modification[]
  total: number
}

interface SiteCountResponse {
  count: number
}

interface SiteParams {
  assembly: string
  chrom: string
  chromStart: number
  chromEnd: number
  strand: Strand
}

interface TargetSitesResponse {
  records: Bed6Record[]
}

interface GenomicContextResponse {
  context: string
}

interface SiteWiseInfo extends EufRecord {
  reference_id: number
  modification_id: number
  rna_type: string
  taxa_short_name: string
  cto: string
  tech: string
}

interface SiteWiseResponse {
  records: SiteWiseInfo[]
}

async function getSitesCount(dialogState: DialogStateStore): Promise<SiteCountResponse> {
  return await handleRequestWithErrorReporting(
    HTTP.get<SiteCountResponse>('/modifications/sites/count'),
    'Failed to load modification sites count',
    dialogState
  )
}

async function getModifications(
  searchParameters: SearchParameters,
  dialogState: DialogStateStore,
  offset?: number,
  limit?: number,
  sortMetas?: DataTableSortMeta[]
): Promise<ModificationResponse> {
  const params = {
    ...getQueryParametersFromSearchParameters(searchParameters, sortMetas),
    by: searchParameters.searchBy === 'Gene/Chrom' ? 'gene' : undefined,
    offset: offset,
    limit: limit
  }
  return await handleRequestWithErrorReporting(
    HTTP.get<ModificationResponse>('/modifications/records', { params: params }),
    'Failed to load modification records',
    dialogState
  )
}

function getQueryParametersFromSearchParameters(
  p: SearchParameters,
  sortMetas?: DataTableSortMeta[]
): ModificationRequest {
  return {
    modification: p.modificationType?.modification_id,
    organism: p.cto?.organism_id,
    technology: p.technologies?.map((x) => x.technology_id),
    rnaType: p.rna_type,
    assembly: p.taxa.assembly.name,
    geneName: p.gene,
    biotypes: p.biotypes,
    features: p.features,
    chrom: p.chrom?.chrom,
    chromStart: p.chromStart,
    chromEnd: p.chromEnd,
    multiSort: formatPrimvueSortMetas(sortMetas)
  }
}

function getModificationExportLink(
  searchParameters: SearchParameters,
  sortMetas?: DataTableSortMeta[],
  getApiUrlCb: (uri: string) => string = getApiUrl
) {
  const rawParams = {
    ...getQueryParametersFromSearchParameters(searchParameters, sortMetas),
    by: searchParameters.searchBy === 'Gene/Chrom' ? 'gene' : undefined,
    format: 'csv'
  }
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(rawParams)) {
    if (v !== undefined && v !== null) {
      if (Array.isArray(v)) {
        v.forEach((x) => params.append(k, x))
      } else {
        params.append(k, String(v))
      }
    }
  }
  return getApiUrlCb('/modifications/records') + '?' + params.toString()
}

function getSiteParams(modification: Modification): SiteParams {
  return {
    assembly: modification.assembly_name,
    chrom: modification.chrom,
    chromStart: modification.start,
    chromEnd: modification.end,
    strand: modification.strand
  }
}

async function getTargetSites(
  modification: Modification,
  target: string,
  dialogState: DialogStateStore
): Promise<Bed6Record[]> {
  const params = getSiteParams(modification)
  const data = await handleRequestWithErrorReporting(
    HTTP.get<TargetSitesResponse>('/modifications/sites/targets', {
      params: { ...params, target }
    }),
    `Failed to load target sites: '${target}'`,
    dialogState
  )
  return data.records
}

async function getGenomicContext(
  modification: Modification,
  context: number,
  dialogState: DialogStateStore
): Promise<string> {
  const params = getSiteParams(modification)
  const data = await handleRequestWithErrorReporting(
    HTTP.get<GenomicContextResponse>('/modifications/sites/context', {
      params: { ...params, window: context }
    }),
    `Failed to load site context: '${context}'`,
    dialogState
  )
  return data.context
}

async function getSiteWiseInfo(
  modification: Modification,
  dialogState: DialogStateStore
): Promise<SiteWiseInfo[]> {
  const params = getSiteParams(modification)
  const data = await handleRequestWithErrorReporting(
    HTTP.get<SiteWiseResponse>('/modifications/sites', { params }),
    'Failed to load modification sites',
    dialogState
  )
  return data.records
}

export {
  type Modification,
  type ModificationResponse,
  type SiteWiseInfo,
  type SiteCountResponse,
  type TargetSitesResponse,
  type GenomicContextResponse,
  type SiteWiseResponse,
  getSitesCount,
  getModifications,
  getModificationExportLink,
  getTargetSites,
  getGenomicContext,
  getSiteWiseInfo
}
