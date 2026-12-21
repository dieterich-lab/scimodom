<script setup lang="ts">
import { useId } from 'vue'
import { type AssemblyRef } from '@/services/assembly'
import FormFieldWrapper from '@/components/ui/FormFieldWrapper.vue'
import AssemblySelect from '@/components/ui/AssemblySelect.vue'
import { type FormFieldProps, FORM_FIELD_DEFAULTS } from '@/utils/ui-style'

interface Props extends FormFieldProps {
  taxaId?: number
  rnaType?: string
}

withDefaults(defineProps<Props>(), FORM_FIELD_DEFAULTS)

const model = defineModel<AssemblyRef>()

const emit = defineEmits<{ (e: 'change', assembly: AssemblyRef | undefined): void }>()

function change(assembly: AssemblyRef | undefined): void {
  emit('change', assembly)
}

const id = useId()
</script>
<template>
  <FormFieldWrapper :field-id="id" :error="error" :ui-style="uiStyle">
    <template v-slot:label>Assembly</template>
    <template v-slot:field>
      <AssemblySelect
        v-model="model"
        :id="id"
        :taxa-id="taxaId"
        :rna-type="rnaType"
        :markAsError="!!error"
        :ui-style="uiStyle"
        @change="change"
      />
    </template>
  </FormFieldWrapper>
</template>
