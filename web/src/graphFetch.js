// Opening a graph whose papers have no reference lists yet starts the fetch
// without being asked. Remembered per browser for a day, so a shelf the
// sources know nothing about isn't asked about on every visit.
const DAY_MS = 24 * 60 * 60 * 1000

export function shouldFetchUnasked(scope, id, graph) {
  if (!graph?.nodes.length || graph.nodes.some((n) => n.has_references)) return false
  const key = `rs_citations_tried:${scope}:${id}`
  try {
    if (Date.now() - (Number(localStorage.getItem(key)) || 0) < DAY_MS) return false
    localStorage.setItem(key, String(Date.now()))
  } catch {
    // Without storage the fetch simply runs once per visit.
  }
  return true
}
