import { test, expect } from 'vitest'
import {
  formatPrimvueSortMetas,
  getOptionsForPrimvueCascadeSelect,
  getOptionsForPrimvueTreeSelect
} from '@/utils/primevue'
import type { DataTableSortMeta } from 'primevue/datatable'

interface TestItem {
  cat1: string
  cat2: string
  value: string
}

const TEST_ITEMS: TestItem[] = [
  { cat1: 'a', cat2: 'x', value: 'aaa2' },
  { cat1: 'a', cat2: 'x', value: 'aaa3' },
  { cat1: 'b', cat2: 'z', value: 'ccc1' },
  { cat1: 'a', cat2: 'y', value: 'bbb2' },
  { cat1: 'a', cat2: 'y', value: 'bbb1' },
  { cat1: 'b', cat2: 'z', value: 'ccc2' },
  { cat1: 'a', cat2: 'x', value: 'aaa1' }
]

test('getOptionsForPrimvueCascadeSelect empty', () => {
  expect(getOptionsForPrimvueCascadeSelect([], ['cat1', 'cat2', 'value'])).toStrictEqual([])
})

test('getOptionsForPrimvueCascadeSelect 1', () => {
  expect(getOptionsForPrimvueCascadeSelect(TEST_ITEMS, ['value'])).toStrictEqual(
    [...TEST_ITEMS].sort((a, b) => a.value.localeCompare(b.value))
  )
})

test('getOptionsForPrimvueCascadeSelect 2', () => {
  expect(getOptionsForPrimvueCascadeSelect(TEST_ITEMS, ['cat1', 'cat2'])).toStrictEqual([
    {
      label: 'a',
      cChildren: [
        { cat1: 'a', cat2: 'x', value: 'aaa2' },
        { cat1: 'a', cat2: 'x', value: 'aaa3' },
        { cat1: 'a', cat2: 'x', value: 'aaa1' },
        { cat1: 'a', cat2: 'y', value: 'bbb2' },
        { cat1: 'a', cat2: 'y', value: 'bbb1' }
      ]
    },
    {
      label: 'b',
      cChildren: [
        { cat1: 'b', cat2: 'z', value: 'ccc1' },
        { cat1: 'b', cat2: 'z', value: 'ccc2' }
      ]
    }
  ])
})

test('getOptionsForPrimvueCascadeSelect with a label function', () => {
  // a level can be computed, e.g. a label made of two properties
  const label = (x: TestItem) => `${x.cat1}/${x.cat2}`
  expect(getOptionsForPrimvueCascadeSelect(TEST_ITEMS, [label, 'value'])).toStrictEqual([
    {
      label: 'a/x',
      cChildren: [
        { cat1: 'a', cat2: 'x', value: 'aaa1' },
        { cat1: 'a', cat2: 'x', value: 'aaa2' },
        { cat1: 'a', cat2: 'x', value: 'aaa3' }
      ]
    },
    {
      label: 'a/y',
      cChildren: [
        { cat1: 'a', cat2: 'y', value: 'bbb1' },
        { cat1: 'a', cat2: 'y', value: 'bbb2' }
      ]
    },
    {
      label: 'b/z',
      cChildren: [
        { cat1: 'b', cat2: 'z', value: 'ccc1' },
        { cat1: 'b', cat2: 'z', value: 'ccc2' }
      ]
    }
  ])
  // also for the leaves (sorting)
  expect(
    getOptionsForPrimvueCascadeSelect(TEST_ITEMS, [(x: TestItem) => x.value]).map(
      (x) => (x as unknown as TestItem).value
    )
  ).toEqual(['aaa1', 'aaa2', 'aaa3', 'bbb1', 'bbb2', 'ccc1', 'ccc2'])
})

test('getOptionsForPrimvueCascadeSelect 3', () => {
  expect(getOptionsForPrimvueCascadeSelect(TEST_ITEMS, ['cat1', 'cat2', 'value'])).toStrictEqual([
    {
      label: 'a',
      cChildren: [
        {
          label: 'x',
          cChildren: [
            { cat1: 'a', cat2: 'x', value: 'aaa1' },
            { cat1: 'a', cat2: 'x', value: 'aaa2' },
            { cat1: 'a', cat2: 'x', value: 'aaa3' }
          ]
        },
        {
          label: 'y',
          cChildren: [
            { cat1: 'a', cat2: 'y', value: 'bbb1' },
            { cat1: 'a', cat2: 'y', value: 'bbb2' }
          ]
        }
      ]
    },
    {
      label: 'b',
      cChildren: [
        {
          label: 'z',
          cChildren: [
            { cat1: 'b', cat2: 'z', value: 'ccc1' },
            { cat1: 'b', cat2: 'z', value: 'ccc2' }
          ]
        }
      ]
    }
  ])
})

test('getOptionsForPrimvueTreeSelect 2', () => {
  expect(getOptionsForPrimvueTreeSelect(TEST_ITEMS, ['cat1', 'cat2'], 'value')).toStrictEqual([
    {
      label: 'a',
      key: '/TreeNodeRoot/a',
      leaf: false,
      children: [
        { label: 'x', key: 'aaa2', leaf: true },
        { label: 'x', key: 'aaa3', leaf: true },
        { label: 'x', key: 'aaa1', leaf: true },
        { label: 'y', key: 'bbb2', leaf: true },
        { label: 'y', key: 'bbb1', leaf: true }
      ]
    },
    {
      label: 'b',
      key: '/TreeNodeRoot/b',
      leaf: false,
      children: [
        { label: 'z', key: 'ccc1', leaf: true },
        { label: 'z', key: 'ccc2', leaf: true }
      ]
    }
  ])
})

test('getOptionsForPrimvueTreeSelect 3', () => {
  expect(
    getOptionsForPrimvueTreeSelect(TEST_ITEMS, ['cat1', 'cat2', 'value'], 'value')
  ).toStrictEqual([
    {
      label: 'a',
      key: '/TreeNodeRoot/a',
      leaf: false,
      children: [
        {
          label: 'x',
          key: '/TreeNodeRoot/a/x',
          leaf: false,
          children: [
            { label: 'aaa1', key: 'aaa1', leaf: true },
            { label: 'aaa2', key: 'aaa2', leaf: true },
            { label: 'aaa3', key: 'aaa3', leaf: true }
          ]
        },
        {
          label: 'y',
          key: '/TreeNodeRoot/a/y',
          leaf: false,
          children: [
            { label: 'bbb1', key: 'bbb1', leaf: true },
            { label: 'bbb2', key: 'bbb2', leaf: true }
          ]
        }
      ]
    },
    {
      label: 'b',
      key: '/TreeNodeRoot/b',
      leaf: false,
      children: [
        {
          label: 'z',
          key: '/TreeNodeRoot/b/z',
          leaf: false,
          children: [
            { label: 'ccc1', key: 'ccc1', leaf: true },
            { label: 'ccc2', key: 'ccc2', leaf: true }
          ]
        }
      ]
    }
  ])
})

test('formatPrimvueSortMeta', () => {
  const input: DataTableSortMeta[] = [
    { field: 'x', order: 1 },
    { field: 'y', order: -1 }
  ]
  expect(formatPrimvueSortMetas(input)).toStrictEqual(['x+asc', 'y+desc'])
})

test.each<{ order: DataTableSortMeta['order']; label: string }>([
  { order: 0, label: 'order 0' },
  { order: undefined, label: 'order undefined' },
  { order: null, label: 'order null' }
])('formatPrimvueSortMetas falls back to bare field name for $label', ({ order }) => {
  expect(formatPrimvueSortMetas([{ field: 'z', order }])).toStrictEqual(['z'])
})

test('formatPrimvueSortMetas skips entries with undefined field', () => {
  const input: DataTableSortMeta[] = [
    { field: undefined, order: 1 },
    { field: 'y', order: -1 }
  ]
  expect(formatPrimvueSortMetas(input)).toStrictEqual(['y+desc'])
})

test('formatPrimvueSortMetas returns an empty array', () => {
  expect(formatPrimvueSortMetas()).toStrictEqual([])
  expect(formatPrimvueSortMetas([])).toStrictEqual([])
})
