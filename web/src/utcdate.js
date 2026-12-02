// API datetimes are UTC, sometimes without an offset.
export function parseUtc(value) {
  if (!value) return null
  return new Date(/(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z')
}

export function shortDateTime(value) {
  const date = parseUtc(value)
  return date ? date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : ''
}
