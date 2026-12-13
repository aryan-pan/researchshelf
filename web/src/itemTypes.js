import { ref } from 'vue'
import { api } from './api.js'

// The kinds of entry (book, thesis, dataset…) and their fields, loaded once.
export const itemTypes = ref([])
let loading = null

export function loadItemTypes() {
  if (!loading) {
    loading = api('/api/item-types')
      .then((types) => (itemTypes.value = types))
      .catch(() => { loading = null })
  }
  return loading
}

export function typeInfo(id) {
  return itemTypes.value.find((t) => t.id === (id || 'article'))
}

export function typeLabel(id) {
  return typeInfo(id)?.label || ''
}
