import { expectTypeOf } from 'vitest'
import { type AssemblyRef } from '@/services/assembly'

expectTypeOf<AssemblyRef>().toEqualTypeOf<{ id: number; name: string }>()
