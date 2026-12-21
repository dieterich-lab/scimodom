<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useDialogState } from '@/stores/DialogState'
import { type AssemblyRef } from '@/services/assembly'
import { getAnnotations } from '@/services/annotation'
import { type GenericFieldProps, GENERIC_FIELD_DEFAULTS } from '@/utils/ui-style'
import Dropdown, { type DropdownChangeEvent } from 'primevue/dropdown'
import { trashRequestErrors } from '@/services/API'

// the assemblies available for an RNA type: those of the taxon with a
// current annotation for the source of the RNA type
interface Props extends GenericFieldProps {
  taxaId?: number
  rnaType?: string
}

const props = withDefaults(defineProps<Props>(), GENERIC_FIELD_DEFAULTS)

const model = defineModel<AssemblyRef>()

// undefined: a chosen assembly no longer applies, the options changed
const emit = defineEmits<{
  (e: 'change', assembly: AssemblyRef | undefined): void
}>()

const dialogState = useDialogState()

const options = ref<AssemblyRef[]>([])
const disabled = computed(() => !options.value?.length)

watch(
  () => [props.taxaId, props.rnaType],
  () => {
    if (model.value !== undefined) {
      model.value = undefined
      emit('change', undefined)
    }
    if (props.taxaId && props.rnaType) {
      getAnnotations({ taxaId: props.taxaId, rnaType: props.rnaType }, dialogState)
        .then((data) => {
          // one annotation per assembly, given the RNA type
          options.value = data.map((x) => ({ id: x.assembly_id, name: x.assembly_name }))
        })
        .catch((e) => {
          options.value = []
          trashRequestErrors(e)
        })
    } else {
      options.value = []
    }
  },
  { immediate: true }
)

function change(event: DropdownChangeEvent) {
  emit('change', event.value)
}
</script>
<template>
  <Dropdown
    v-model="model"
    :id="id"
    :options="options"
    option-label="name"
    placeholder="Select assembly"
    :class="markAsError ? props.uiStyle.errorClasses : undefined"
    :disabled="disabled"
    @change="change"
  />
</template>
