import { ref } from 'vue'
import { api } from './api.js'

// What semantic search and asking can do on this server; loaded once per page.
export const semanticStatus = ref(null)
let loading = null

export function loadSemanticStatus(force = false) {
  if (force || !loading) {
    loading = api('/api/semantic/status')
      .then((s) => (semanticStatus.value = s))
      .catch(() => {
        loading = null
        return null
      })
  }
  return loading
}
