/**
 * Photos of pages → one PDF, built in the browser: each photo is scaled,
 * optionally cleaned up for print (greyscale, stretched contrast), encoded
 * as JPEG and placed on its own page (JPEG is a native PDF image filter,
 * so no PDF library is needed). The server then treats it like any upload
 * and its OCR fallback, when installed, makes the text searchable.
 */

const MAX_SIDE = 2000
const DPI = 150

function loadImage(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      resolve(img)
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error(`${file.name} isn't an image this browser can read`))
    }
    img.src = url
  })
}

/** Greyscale with the darkest and lightest 2% stretched to black and white. */
function enhance(ctx, w, h) {
  const data = ctx.getImageData(0, 0, w, h)
  const px = data.data
  const hist = new Uint32Array(256)
  for (let i = 0; i < px.length; i += 4) {
    const y = (px[i] * 299 + px[i + 1] * 587 + px[i + 2] * 114) / 1000
    px[i] = y
    hist[y | 0] += 1
  }
  const total = px.length / 4
  let lo = 0
  let hi = 255
  for (let acc = 0; lo < 255 && (acc += hist[lo]) < total * 0.02; lo += 1);
  for (let acc = 0; hi > 0 && (acc += hist[hi]) < total * 0.02; hi -= 1);
  const span = Math.max(1, hi - lo)
  for (let i = 0; i < px.length; i += 4) {
    const v = Math.max(0, Math.min(255, ((px[i] - lo) * 255) / span))
    px[i] = px[i + 1] = px[i + 2] = v
  }
  ctx.putImageData(data, 0, 0)
}

export async function pageJpeg(file, { clean = true, rotate = 0 } = {}) {
  const img = await loadImage(file)
  const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight))
  const w0 = Math.round(img.naturalWidth * scale)
  const h0 = Math.round(img.naturalHeight * scale)
  const turned = rotate % 180 !== 0
  const canvas = document.createElement('canvas')
  canvas.width = turned ? h0 : w0
  canvas.height = turned ? w0 : h0
  const ctx = canvas.getContext('2d', { willReadFrequently: clean })
  ctx.translate(canvas.width / 2, canvas.height / 2)
  ctx.rotate((rotate * Math.PI) / 180)
  ctx.drawImage(img, -w0 / 2, -h0 / 2, w0, h0)
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  if (clean) enhance(ctx, canvas.width, canvas.height)
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.85))
  return { bytes: new Uint8Array(await blob.arrayBuffer()), width: canvas.width, height: canvas.height }
}

/** Pages ({bytes, width, height} JPEGs) → a PDF Blob. */
export function buildPdf(pages, title = '') {
  const enc = new TextEncoder()
  const chunks = []
  const offsets = []
  let length = 0
  const push = (part) => {
    const bytes = typeof part === 'string' ? enc.encode(part) : part
    chunks.push(bytes)
    length += bytes.length
  }
  const object = (n, parts) => {
    offsets[n] = length
    push(`${n} 0 obj\n`)
    for (const part of parts) push(part)
    push('\nendobj\n')
  }
  const esc = (s) => s.replace(/[\\()]/g, (c) => `\\${c}`).replace(/[^\x20-\x7e]/g, '')

  push('%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
  const kids = pages.map((_, i) => `${3 + i * 3} 0 R`).join(' ')
  object(1, ['<< /Type /Catalog /Pages 2 0 R >>'])
  object(2, [`<< /Type /Pages /Kids [${kids}] /Count ${pages.length} >>`])
  pages.forEach((page, i) => {
    const n = 3 + i * 3
    const w = ((page.width * 72) / DPI).toFixed(2)
    const h = ((page.height * 72) / DPI).toFixed(2)
    object(n, [`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${w} ${h}] /Resources << /XObject << /Im0 ${n + 1} 0 R >> >> /Contents ${n + 2} 0 R >>`])
    object(n + 1, [
      `<< /Type /XObject /Subtype /Image /Width ${page.width} /Height ${page.height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${page.bytes.length} >>\nstream\n`,
      page.bytes,
      '\nendstream',
    ])
    const content = `q ${w} 0 0 ${h} 0 0 cm /Im0 Do Q`
    object(n + 2, [`<< /Length ${content.length} >>\nstream\n${content}\nendstream`])
  })
  const info = 3 + pages.length * 3
  object(info, [`<< /Title (${esc(title)}) /Producer (ResearchShelf) >>`])
  const xref = length
  let table = `xref\n0 ${info + 1}\n0000000000 65535 f \n`
  for (let n = 1; n <= info; n += 1) table += `${String(offsets[n]).padStart(10, '0')} 00000 n \n`
  push(table)
  push(`trailer\n<< /Size ${info + 1} /Root 1 0 R /Info ${info} 0 R >>\nstartxref\n${xref}\n%%EOF\n`)
  return new Blob(chunks, { type: 'application/pdf' })
}
