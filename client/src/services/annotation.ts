import { Cache } from '@/utils/cache'
import { type DialogStateStore } from '@/stores/DialogState'
import { handleRequest, handleRequestWithErrorReporting, HTTP } from '@/services/API'

// live: the annotation annotates datasets; ready: none yet
type AnnotationState = 'live' | 'ready'

interface Annotation {
  id: number
  source: string
  release: string
  archive: string | null
  browse_url: string | null
  assembly_id: number
  assembly_name: string
  taxa_id: number
  taxa_name: string
  state: AnnotationState
}

interface AnnotationParams {
  taxaId?: number
  // the source of its annotations, i.e. the assemblies available for it
  rnaType?: string
}

// cf. scimodom.utils.specs.enums.AnnotationSource. The cache holds
// every source; only the lookups below are Ensembl-specific
const ENSEMBL = 'ensembl'

// the annotations of the data in Sci-ModoM, which do not change
// during a session
class AnnotationCache extends Cache<Annotation[]> {
  async getPromise(): Promise<Annotation[]> {
    return await handleRequest(
      HTTP.get<Annotation[]>('/catalogs/annotations', { params: { state: 'live' } }),
      'Failed to load annotations'
    )
  }
}

const annotationCache = new AnnotationCache()

// every current annotation, not cached: e.g. for the assemblies
// available for an RNA type, which an administrator may just have added
async function getAnnotations(
  params: AnnotationParams,
  dialogState: DialogStateStore
): Promise<Annotation[]> {
  return await handleRequestWithErrorReporting(
    HTTP.get<Annotation[]>('/catalogs/annotations', { params }),
    'Failed to load annotations',
    dialogState
  )
}

// the current annotation of an assembly (names are unique), by source
async function getEnsemblAnnotation(assemblyName: string): Promise<Annotation | undefined> {
  return (await annotationCache.getData()).find(
    (x) => x.assembly_name === assemblyName && x.source === ENSEMBL
  )
}

async function getEnsemblBrowseUrl(assemblyName: string): Promise<string | null> {
  return (await getEnsemblAnnotation(assemblyName))?.browse_url ?? null
}

export {
  type Annotation,
  type AnnotationParams,
  type AnnotationState,
  annotationCache,
  getAnnotations,
  getEnsemblBrowseUrl
}
