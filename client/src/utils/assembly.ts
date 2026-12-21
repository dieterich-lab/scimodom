import { type AssemblyRef } from '@/services/assembly'

// e.g. "H. sapiens (GRCh38)", for an organism with records on an assembly
function formatTaxaInAssembly(x: { taxa_short_name: string; assembly: AssemblyRef }): string {
  return `${x.taxa_short_name} (${x.assembly.name})`
}

// e.g. "HeLa · H. sapiens (GRCh38)"
function formatCtoInAssembly(x: {
  cto: string
  taxa_short_name: string
  assembly: AssemblyRef
}): string {
  return `${x.cto} · ${formatTaxaInAssembly(x)}`
}

export { formatTaxaInAssembly, formatCtoInAssembly }
