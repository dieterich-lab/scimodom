<script setup lang="ts">
import { ref, watch } from 'vue'
import { type TaxaInAssembly, taxaInAssemblySelectionCache } from '@/services/selection'
import CascadeSelect, { type CascadeSelectChangeEvent } from 'primevue/cascadeselect'
import { type CascadeItem, getOptionsForPrimvueCascadeSelect } from '@/utils/primevue'
import { GENERIC_FIELD_DEFAULTS, type GenericFieldProps } from '@/utils/ui-style'
import { formatTaxaInAssembly } from '@/utils/assembly'

interface Props extends GenericFieldProps {
  modificationIds?: number[]
  placeholder?: string
  disabled?: boolean
}
const props = withDefaults(defineProps<Props>(), {
  ...GENERIC_FIELD_DEFAULTS,
  placeholder: 'Select organism',
  disabled: false
})

// an organism with records, one choice per assembly
const model = defineModel<TaxaInAssembly>()

const emit = defineEmits<{
  (e: 'change', taxa: TaxaInAssembly): void
}>()

const options = ref<CascadeItem<TaxaInAssembly>[]>([])

watch(
  () => props.modificationIds,
  () => {
    taxaInAssemblySelectionCache.getData().then((data) => {
      options.value = getOptionsForPrimvueCascadeSelect(data, [
        (x) => (x.kingdom ? x.kingdom : x.domain),
        formatTaxaInAssembly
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
    v-model="model"
    :id="id"
    :options="options"
    :optionLabel="formatTaxaInAssembly"
    optionGroupLabel="label"
    :optionGroupChildren="['cChildren']"
    :placeholder="placeholder"
    :pt="{
      root: { class: 'w-full md:w-full' }
    }"
    :ptOptions="{ mergeProps: true }"
    :class="markAsError ? props.uiStyle.errorClasses : undefined"
    :disabled="disabled"
    @change="change"
  />
</template>
