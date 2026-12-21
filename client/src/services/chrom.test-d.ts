import { expectTypeOf } from 'vitest'
import { type Chrom, getChroms } from '@/services/chrom'

expectTypeOf(getChroms).returns.resolves.toEqualTypeOf<Chrom[]>()
