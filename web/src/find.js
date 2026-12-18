// The search dialog (App.vue renders it): open it from anywhere, optionally
// with words already typed.
import { ref } from 'vue'

export const findOpen = ref(false)
export const findStart = ref('')

export function openFind(words = '') {
  findStart.value = words
  findOpen.value = true
}
