import { type Annotation } from '@/services/annotation'

function formatAssemblies(annotations: readonly Annotation[]): string {
  return formatList(unique(annotations.map((x) => `${x.assembly_name} (${x.taxa_name})`)))
}

function formatReleases(annotations: readonly Annotation[]): string {
  return formatList(unique(annotations.map((x) => `${sourceLabel(x.source)} release ${x.release}`)))
}

// "unknown" sources are capitalised, cosmetic only
const SOURCE_LABELS: Record<string, string> = {
  ensembl: 'Ensembl',
  gtrnadb: 'GtRNAdb'
}

function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? capitalise(source)
}

function formatList(values: readonly string[]): string {
  if (values.length < 2) {
    return values.join('')
  }
  return `${values.slice(0, -1).join(', ')} and ${values[values.length - 1]}`
}

function unique(values: string[]): string[] {
  return [...new Set(values)].sort()
}

function capitalise(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

export { formatAssemblies, formatReleases }
