// Private - only exported for testing
import type { DataTableSortMeta } from 'primevue/datatable'

interface CascadeItem<T> {
  label: string
  cChildren: (T | CascadeItem<T>)[]
}

// Unfortunately primvue does not export there TreeNode.
// So we have to define a subset of it.
interface TreeNode {
  label: string
  key: string
  children?: TreeNode[]
  leaf: boolean
}

// a level of the cascade: a property, or a function for a computed label
type CascadeKey<T> = keyof T | ((item: T) => string)

function getCascadeLabel<T>(item: T, key: CascadeKey<T>): string {
  return typeof key === 'function' ? key(item) : `${item[key]}`
}

function getOptionsForPrimvueCascadeSelect<T>(
  data: Readonly<T[]>,
  keys: Readonly<CascadeKey<T>[]>
): CascadeItem<T>[] {
  const root: CascadeItem<T> = { label: 'root', cChildren: [] }
  for (const item of data) {
    addItemToCascadeOptions(root, item, keys)
  }
  sortCascadeOptions(root, keys)
  return root.cChildren as CascadeItem<T>[]
}

function addItemToCascadeOptions<T>(
  parent: CascadeItem<T>,
  item: T,
  keys: Readonly<CascadeKey<T>[]>
) {
  for (const k of keys.slice(0, -1)) {
    const label = getCascadeLabel(item, k)
    const matchingNodes = parent.cChildren.filter((x) => (x as CascadeItem<T>).label === label)
    if (matchingNodes.length > 0) {
      parent = matchingNodes[0] as CascadeItem<T>
    } else {
      const newNode: CascadeItem<T> = { label: label, cChildren: [] as CascadeItem<T>[] }
      parent.cChildren.push(newNode)
      parent = newNode
    }
  }
  parent.cChildren.push(item)
}

function sortCascadeOptions<T>(parent: CascadeItem<T>, keys: Readonly<CascadeKey<T>[]>) {
  if (keys.length === 1) {
    const key = keys[0]
    const leaves = parent.cChildren as T[]
    leaves.sort((a, b) => getCascadeLabel(a, key).localeCompare(getCascadeLabel(b, key)))
  } else {
    const nodes = parent.cChildren as CascadeItem<T>[]
    nodes.sort((a, b) => `${a.label}`.localeCompare(`${b.label}`))
    for (const c of nodes) {
      sortCascadeOptions(c, keys.slice(1))
    }
  }
}

function getOptionsForPrimvueTreeSelect<T, K extends keyof T>(
  data: T[],
  keys: [K, ...K[]],
  idKey: K
): TreeNode[] {
  const nodes: TreeNode[] = []
  for (const item of data) {
    addItemToTreeNodes(nodes, item, keys, idKey)
  }
  return sortTreeNodes(nodes)
}

const TREENODE_NOLEAF_PREFIX = '/TreeNodeRoot/'

function addItemToTreeNodes<T, K extends keyof T>(
  nodes: TreeNode[],
  item: T,
  keys: [K, ...K[]],
  idKey: K
) {
  let presentNodes = nodes
  let keyPrefix = TREENODE_NOLEAF_PREFIX
  for (const key of keys.slice(0, -1)) {
    const label = `${item[key]}`
    const keyString = `${keyPrefix}${label}`
    const foundNodes = presentNodes.filter((x) => x.key === keyString)
    let nodeToChange: TreeNode
    if (foundNodes.length > 0) {
      nodeToChange = foundNodes[0]
    } else {
      nodeToChange = { key: keyString, label: label, leaf: false }
      presentNodes.push(nodeToChange)
    }
    if (!nodeToChange.children) {
      nodeToChange.children = []
    }
    presentNodes = nodeToChange.children
    keyPrefix = `${keyString}/`
  }
  const lastLabelKey = keys[keys.length - 1]
  presentNodes.push({ key: `${item[idKey]}`, label: `${item[lastLabelKey]}`, leaf: true })
}

function getResultsFromTreeNodeChangeEvent<T, K extends keyof T>(
  event: string[],
  options: T[],
  key: K
): T[] {
  //
  // Evil Magic lurks here!
  //
  // The Primvue TreeSelect documentation lies.
  // The Primvue TreeSelect TypeScript types lie too.
  // The 'change' emit claims to return an array of strings. Instead, it returns on object,
  // which has the 'keys' of the selected nodes as data. So we need to frist cast it.
  // Should any key of our options type T collide with keys we assign to the intermediate nodes
  // (prefixed with TREENODE_NOLEAF_PREFIX), we are doomed ...
  const trueResult = event as object
  return options.filter((x) => String(x[key]) in trueResult)
}

function sortTreeNodes(nodes: TreeNode[]): TreeNode[] {
  for (const node of nodes) {
    if (node.children) {
      sortTreeNodes(node.children)
    }
  }
  return nodes.sort((a, b) => {
    const aLabel = a.label ? a.label : ''
    const bLabel = b.label ? b.label : ''
    return aLabel.localeCompare(bLabel)
  })
}

function formatPrimvueSortMetas(sortMetas?: DataTableSortMeta[]): string[] {
  const results: string[] = []
  if (sortMetas) {
    sortMetas.forEach((x) => {
      if (x.field === undefined) {
        return
      }
      if (typeof x.field === 'function') {
        throw new Error('Not implemented! Please fix me!')
      }
      switch (x.order) {
        case 1:
          results.push(`${x.field}+asc`)
          break
        case -1:
          results.push(`${x.field}+desc`)
          break
        default:
          results.push(x.field)
      }
    })
  }
  return results
}

export {
  type CascadeItem,
  type CascadeKey,
  type TreeNode,
  getOptionsForPrimvueCascadeSelect,
  getOptionsForPrimvueTreeSelect,
  getResultsFromTreeNodeChangeEvent,
  formatPrimvueSortMetas
}
