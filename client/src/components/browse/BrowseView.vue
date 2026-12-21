<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { FilterMatchMode, FilterOperator } from 'primevue/api'
import Divider from 'primevue/divider'
import InputText from 'primevue/inputtext'
import Button from 'primevue/button'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'

import { getApiUrl } from '@/services/API.js'
import { allDatasetsCache, type DatasetWithProject } from '@/services/dataset'
import { allProjectsByIdCache } from '@/services/project'
import StyledHeadline from '@/components/ui/StyledHeadline.vue'
import SubTitle from '@/components/ui/SubTitle.vue'
import DatasetInfo from '@/components/browse/DatasetInfo.vue'
import DefaultLayout from '@/components/layout/DefaultLayout.vue'
import SectionLayout from '@/components/layout/SectionLayout.vue'
import type { DataTableFilterMeta, DataTableFilterMetaData } from 'primevue/datatable'

const props = defineProps<{
  initialSearchString?: string
}>()

const records = ref<DatasetWithProject[]>([])
const showDetails = ref<boolean>(false)
const selectedDataset = ref<DatasetWithProject>()
const dt = ref()

// todo
// const status = ref(['public', 'restricted'])

type MyFilters = DataTableFilterMeta & { global: DataTableFilterMetaData }

function getFilters(searchString: string = ''): MyFilters {
  return {
    global: { value: searchString, matchMode: FilterMatchMode.CONTAINS },
    rna_type: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    },
    modifications: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    },
    tech: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    },
    taxa_short_name: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    },
    assembly_name: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    },
    cto: {
      operator: FilterOperator.AND,
      constraints: [{ value: null, matchMode: FilterMatchMode.EQUALS }]
    }
  }
}

const filters = ref<MyFilters>(getFilters(props.initialSearchString))

function resetFilters() {
  filters.value = getFilters()
}

const getFileName = () => {
  return (
    'scimodom_browse_' +
    new Date()
      .toISOString()
      .replace(/:/g, '')
      .replace(/[.]\d+Z/, '')
  )
}

const onExport = () => {
  dt.value.exportCSV()
}

const onOverlay = (record: DatasetWithProject) => {
  selectedDataset.value = { ...record }
  showDetails.value = true
}

onMounted(async () => {
  const [datasets, projectsById] = await Promise.all([
    allDatasetsCache.getData(),
    allProjectsByIdCache.getData()
  ])
  records.value = datasets.map((dataset) => {
    const project = projectsById.get(dataset.project_id)
    return {
      ...dataset,
      project_title: project?.project_title ?? '',
      project_summary: project?.project_summary ?? '',
      doi: project?.doi ?? null,
      pmid: project?.pmid ?? null
    }
  })
})
</script>

<template>
  <DefaultLayout>
    <SectionLayout>
      <StyledHeadline text="Browse the data repository" />
      <SubTitle>Use filters to find available dataset</SubTitle>

      <Divider />

      <div>
        <div>
          <DataTable
            :value="records"
            dataKey="dataset_id"
            ref="dt"
            :exportFilename="getFileName()"
            :paginator="true"
            :rows="5"
            stripedRows
            v-model:filters="filters"
            filterDisplay="menu"
            :globalFilterFields="[
              'project_id',
              'dataset_id',
              'dataset_title',
              'project_title',
              'project_summary',
              'date_published',
              'date_added',
              'doi',
              'pmid',
              'rna_type',
              'modifications',
              'tech',
              'taxa_short_name',
              'assembly_name',
              'cto'
            ]"
            paginatorTemplate="FirstPageLink PrevPageLink CurrentPageReport NextPageLink LastPageLink  RowsPerPageDropdown"
            :rowsPerPageOptions="[5, 10, 25]"
            currentPageReportTemplate="Showing {first} to {last} of {totalRecords} records"
          >
            <template #header>
              <div class="grid grid-cols-3 gap-4">
                <div class="col-span-2 space-x-2">
                  <span class="p-input-icon-left">
                    <!-- <i class="pi pi-search text-sm text-crmb" /> -->
                    <InputText
                      size="small"
                      v-model="filters['global'].value"
                      placeholder="Search"
                      :pt="{
                        root: ({ context }) => ({
                          class: [
                            {
                              'hover:border-secondary-500 dark:hover:border-secondary-400':
                                !context.disabled,
                              'focus:outline-none focus:outline-offset-0 focus:ring focus:ring-secondary-500 dark:focus:ring-secondary-400':
                                !context.disabled
                            }
                          ]
                        })
                      }"
                      :ptOptions="{ mergeProps: true }"
                    />
                  </span>
                  <Button
                    icon="pi pi-filter-slash"
                    size="small"
                    label="Clear"
                    severity="secondary"
                    outlined
                    raised
                    @click="resetFilters()"
                  />
                </div>
                <div class="text-right">
                  <Button
                    icon="pi pi-external-link"
                    size="small"
                    label="Export"
                    severity="secondary"
                    raised
                    @click="onExport()"
                  />
                </div>
              </div>
            </template>
            <template #empty> No results found. </template>
            <Column field="project_id" header="SMID" style="display: none"></Column>
            <Column field="project_title" header="Project title" style="display: none"></Column>
            <Column field="dataset_id" header="EUFID" style="width: 5%"></Column>
            <Column field="dataset_title" header="Dataset title" style="width: 25%"></Column>
            <Column field="rna_type" header="RNA" filterField="rna_type" style="width: 5%">
              <template #body="{ data }">
                {{ data.rna_type }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by RNA type"
                />
              </template>
            </Column>
            <Column
              field="modifications"
              header="Modification"
              filterField="modifications"
              style="width: 10%"
            >
              <template #body="{ data }">
                {{ data.modifications }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by modification"
                />
              </template>
            </Column>
            <Column
              field="taxa_short_name"
              header="Organism"
              filterField="taxa_short_name"
              style="width: 10%"
            >
              <template #body="{ data }">
                {{ data.taxa_short_name }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by organism"
                />
              </template>
            </Column>
            <Column
              field="assembly_name"
              header="Assembly"
              filterField="assembly_name"
              style="width: 5%"
            >
              <template #body="{ data }">
                {{ data.assembly_name }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by assembly"
                />
              </template>
            </Column>
            <Column field="cto" header="Cell/Tissue" filterField="cto" style="width: 10%">
              <template #body="{ data }">
                {{ data.cto }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by cell, tissue, organ"
                />
              </template>
            </Column>
            <Column field="tech" header="Technology" filterField="tech" style="width: 10%">
              <template #body="{ data }">
                {{ data.tech }}
              </template>
              <template #filter="{ filterModel }">
                <InputText
                  v-model="filterModel.value"
                  type="text"
                  class="p-column-filter"
                  placeholder="Search by technology"
                />
              </template>
            </Column>

            <!-- export columns shown in dialog -->
            <Column field="sequencing_platform" header="Platform" style="display: none"></Column>
            <Column field="basecalling" header="Basecalling" style="display: none"></Column>
            <Column
              field="bioinformatics_workflow"
              header="Bioinformatics"
              style="display: none"
            ></Column>
            <Column field="experiment" header="Experiment" style="display: none"></Column>
            <Column field="project_summary" header="Project summary" style="display: none"></Column>
            <Column field="doi" header="DOI" style="display: none"></Column>
            <Column field="pmid" header="PMID" style="display: none"></Column>

            <Column :exportable="false" style="width: 5%">
              <template #header>
                <span v-tooltip.top="'Click for dataset information'">Info</span>
              </template>
              <template #body="slotProps">
                <Button
                  icon="pi pi-info"
                  outlined
                  rounded
                  severity="secondary"
                  @click="onOverlay(slotProps.data)"
                />
              </template>
            </Column>
            <Column :exportable="false" field="dataset_id" style="width: 5%">
              <template #body="{ data }">
                <a :href="getApiUrl(`/datasets/${data.dataset_id}/bedrmod`)">
                  <Button text severity="secondary" label="Download" />
                </a>
              </template>
            </Column>
          </DataTable>
        </div>

        <DatasetInfo v-model:visible="showDetails" :dataset="selectedDataset" />
      </div>
    </SectionLayout>
  </DefaultLayout>
</template>
'
