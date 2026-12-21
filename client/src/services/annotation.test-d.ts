import { expectTypeOf } from 'vitest'
import {
  type Annotation,
  type AnnotationState,
  annotationCache,
  getAnnotations,
  getEnsemblBrowseUrl
} from '@/services/annotation'

expectTypeOf(annotationCache.getData).returns.resolves.toEqualTypeOf<readonly Annotation[]>()
expectTypeOf(getAnnotations).returns.resolves.toEqualTypeOf<Annotation[]>()
expectTypeOf(getEnsemblBrowseUrl).returns.resolves.toEqualTypeOf<string | null>()
expectTypeOf<Annotation['state']>().toEqualTypeOf<AnnotationState>()
