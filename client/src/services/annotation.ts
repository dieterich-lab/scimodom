import { Cache } from '@/utils/cache'
import { handleRequest, HTTP } from '@/services/API'

interface Annotation {
  id: number
  source: string
  release: number
  archive: string | null
  browse_url: string | null
  assembly_id: number
  assembly_name: string
  taxa_id: number
  taxa_name: string
}

// cf. scimodom.utils.specs.enums.AnnotationSource. The cache holds
// every source; only the lookups below are Ensembl-specific
const ENSEMBL = 'ensembl'

class AnnotationCache extends Cache<Annotation[]> {
  async getPromise(): Promise<Annotation[]> {
    return await handleRequest(
      HTTP.get<Annotation[]>('/catalogs/annotations'),
      'Failed to load annotations'
    )
  }
}

const annotationCache = new AnnotationCache()

async function getEnsemblAnnotation(taxaId: number): Promise<Annotation | undefined> {
  return (await annotationCache.getData()).find((x) => x.taxa_id === taxaId && x.source === ENSEMBL)
}

async function getEnsemblBrowseUrl(taxaId: number): Promise<string | null> {
  return (await getEnsemblAnnotation(taxaId))?.browse_url ?? null
}

export { type Annotation, annotationCache, getEnsemblBrowseUrl }
