interface TechnologySelectionExtraProps {
  modificationIds?: number[]
  organismId?: number
  // the assembly the records are on: the technologies of the
  // selections on it (any assembly if not given)
  assemblyId?: number
  placeholder?: string
  disabled?: boolean
}

const TECHNOLOGY_SELECTION_DEFAULTS = {
  placeholder: 'Select technology',
  disabled: false
}

export { type TechnologySelectionExtraProps, TECHNOLOGY_SELECTION_DEFAULTS }
