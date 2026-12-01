import { ref } from 'vue'
import { reportError } from '../../api.js'

/** The key created most recently in this visit; its token is shown once
 * and fills in the Connect an agent snippets. */
export const freshKey = ref(null)

export const copied = ref('')

export async function copy(text, which) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    reportError("Couldn't copy — the browser blocked clipboard access")
    return
  }
  copied.value = which
  setTimeout(() => (copied.value = ''), 1400)
}
