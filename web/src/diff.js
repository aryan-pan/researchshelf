// Line diff for comparing manuscript versions: a list of
// { type: 'same' | 'add' | 'del', text } rows, with long unchanged runs
// folded into { type: 'skip', count } around the changes.

function lcsRows(a, b) {
  const n = a.length
  const m = b.length
  const table = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1))
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1])
    }
  }
  const rows = []
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      rows.push({ type: 'same', text: a[i] })
      i++
      j++
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      rows.push({ type: 'del', text: a[i++] })
    } else {
      rows.push({ type: 'add', text: b[j++] })
    }
  }
  while (i < n) rows.push({ type: 'del', text: a[i++] })
  while (j < m) rows.push({ type: 'add', text: b[j++] })
  return rows
}

export function lineDiff(before, after, context = 2) {
  const a = String(before ?? '').split('\n')
  const b = String(after ?? '').split('\n')
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let endA = a.length
  let endB = b.length
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA--
    endB--
  }
  const midA = a.slice(start, endA)
  const midB = b.slice(start, endB)
  let middle
  if (midA.length * midB.length > 2_000_000) {
    middle = [...midA.map((text) => ({ type: 'del', text })), ...midB.map((text) => ({ type: 'add', text }))]
  } else {
    middle = lcsRows(midA, midB)
  }
  const rows = [
    ...a.slice(0, start).map((text) => ({ type: 'same', text })),
    ...middle,
    ...a.slice(endA).map((text) => ({ type: 'same', text })),
  ]
  const keep = rows.map(() => false)
  rows.forEach((row, index) => {
    if (row.type === 'same') return
    for (let k = Math.max(0, index - context); k <= Math.min(rows.length - 1, index + context); k++) keep[k] = true
  })
  const out = []
  let skipped = 0
  rows.forEach((row, index) => {
    if (keep[index]) {
      if (skipped) out.push({ type: 'skip', count: skipped })
      skipped = 0
      out.push(row)
    } else {
      skipped++
    }
  })
  if (skipped) out.push({ type: 'skip', count: skipped })
  return out
}

export function diffStats(rows) {
  return {
    added: rows.filter((r) => r.type === 'add').length,
    removed: rows.filter((r) => r.type === 'del').length,
  }
}
