<script setup lang="ts">
import { ref, watch } from 'vue'
import CascadeSelect, { type CascadeSelectChangeEvent } from 'primevue/cascadeselect'
import {
  type CtoInAssembly,
  type SelectionBase,
  getCtosInAssembly,
  getCtosInAssemblyByModificationIds,
  resolveSelections
} from '@/services/selection'
import { type CascadeItem, getOptionsForPrimvueCascadeSelect } from '@/utils/primevue'
import { formatCtoInAssembly, formatTaxaInAssembly } from '@/utils/assembly'

// a cto with records on two assemblies is two choices, grouped by
// organism and assembly, e.g. "H. sapiens (GRCh38)"
const props = withDefaults(
  defineProps<{
    placeholder?: string
    error?: string
    modificationIds?: number[]
    // choose from these selections (e.g. of a project) instead of all selections
    selections?: readonly SelectionBase[]
    cls?: string
    disabled?: boolean
  }>(),
  {
    placeholder: 'Select organism',
    disabled: false
  }
)

const model = defineModel<CtoInAssembly>()

const emit = defineEmits<{
  (e: 'change', cto: CtoInAssembly): void
}>()

const options = ref<CascadeItem<CtoInAssembly>[]>([])

watch(
  () => [props.modificationIds, props.selections],
  () => {
    resolveSelections(props.selections).then((available) => {
      const ctos = props.modificationIds
        ? getCtosInAssemblyByModificationIds(available, props.modificationIds)
        : getCtosInAssembly(available)
      options.value = getOptionsForPrimvueCascadeSelect(ctos, [
        (x) => (x.kingdom ? x.kingdom : x.domain),
        formatTaxaInAssembly,
        'cto'
      ])
    })
  },
  { immediate: true }
)

function change(data: CascadeSelectChangeEvent) {
  emit('change', data.value)
}
</script>
<template>
  <CascadeSelect
    @change="change"
    v-model="model"
    :options="options"
    optionLabel="cto"
    optionGroupLabel="label"
    :optionGroupChildren="['cChildren', 'cChildren']"
    :placeholder="placeholder"
    :pt="{
      root: { class: 'w-full md:w-full' }
    }"
    :ptOptions="{ mergeProps: true }"
    :class="cls"
    :disabled="disabled"
  >
    <!-- the cto alone is ambiguous once chosen: show its organism and assembly -->
    <template #value="{ value, placeholder: text }">
      {{ value ? formatCtoInAssembly(value) : text }}
    </template>
  </CascadeSelect>
</template>
