import { expectTypeOf } from 'vitest'
import {
  selectionsCache,
  getSelectionsByIds,
  getSelectionsByAssemblyId,
  getModificationTypesByRnaType,
  getCtosInAssembly,
  getCtosInAssemblyByModificationIds,
  getSelectionsInAssembly,
  taxaInAssemblySelectionCache,
  getTechnologiesByModificationIdsAndOrganismId,
  getProjectSelections,
  type ProjectSelection,
  type Selection,
  type SelectionBase,
  type ModificationType,
  type CtoInAssembly,
  type TaxaInAssembly,
  type Technology
} from '@/services/selection'

expectTypeOf(selectionsCache.getPromise).returns.resolves.toEqualTypeOf<Selection[]>()
expectTypeOf(getSelectionsByIds).returns.resolves.toEqualTypeOf<Selection[]>()
expectTypeOf(getSelectionsByAssemblyId).returns.resolves.toEqualTypeOf<Selection[]>()
expectTypeOf(getProjectSelections).returns.resolves.toEqualTypeOf<ProjectSelection[]>()
expectTypeOf(getModificationTypesByRnaType).returns.toEqualTypeOf<ModificationType[]>()
expectTypeOf(getCtosInAssembly).returns.toEqualTypeOf<CtoInAssembly[]>()
expectTypeOf(getCtosInAssemblyByModificationIds).returns.toEqualTypeOf<CtoInAssembly[]>()
// the type of the selections given is kept
expectTypeOf(getSelectionsInAssembly<ProjectSelection>).returns.toEqualTypeOf<ProjectSelection[]>()
expectTypeOf(taxaInAssemblySelectionCache.getData).returns.resolves.toEqualTypeOf<
  Readonly<TaxaInAssembly[]>
>()
// an organism in an assembly is an organism, so a cto in an assembly is one too
expectTypeOf<CtoInAssembly>().toMatchTypeOf<TaxaInAssembly>()
expectTypeOf(getTechnologiesByModificationIdsAndOrganismId).returns.toEqualTypeOf<Technology[]>()
expectTypeOf<Selection>().toMatchTypeOf<SelectionBase>()
expectTypeOf<ProjectSelection>().toMatchTypeOf<SelectionBase>()
// null if there is no dataset yet
expectTypeOf<ProjectSelection['selection_id']>().toEqualTypeOf<number | null>()
