// Plain-English display names for model IDs, whatever harness reported them.
//
// Proprietary IDs (claude-*, gpt-*, gemini-*) keep their short display form.
// Everything else is parsed generically: namespace/name:tag, sizes, MoE
// active sizes, GGUF and quantization suffixes. The raw ID is never used as
// the display name when a family, version and size can be recovered, and a
// local or open-weights build gets a descriptor for hover text. Grouping
// stays on the raw ID in Python, so distinct quants never merge.

const PROPRIETARY = /^(claude|gpt|gemini)-/i

const FAMILY = {
  qwen: 'Qwen', claude: 'Claude', llama: 'Llama', mistral: 'Mistral',
  gemma: 'Gemma', deepseek: 'DeepSeek', phi: 'Phi', codestral: 'Codestral',
  glm: 'GLM', gpt: 'GPT', codegemma: 'CodeGemma', nvidia: 'NVIDIA'
}

const QUANT = /^(IQ\d(?:[._][A-Z0-9]+)*|Q\d(?:[._][A-Z0-9]+)*|INT\d+|FP\d+|BF\d+|F\d+|AWQ(?:[._][A-Z0-9]+)?|GPTQ(?:[._][A-Z0-9]+)?)$/i
const TOTAL_ACTIVE = /^(\d+(?:\.\d+)?)B-A(\d+(?:\.\d+)?)B$/i
const TOTAL = /^(\d+(?:\.\d+)?)B$/i
const ACTIVE = /^A(\d+(?:\.\d+)?)B$/i
const FAMILY_VERSION = /^([A-Za-z]+?)(\d+(?:\.\d+)?)$/

function titleToken(token) {
  const known = FAMILY[token.toLowerCase()]
  if (known) return known
  if (token.toLowerCase() === 'moe') return 'MoE'
  if (token === token.toUpperCase() && token.length <= 4) return token
  return token.charAt(0).toUpperCase() + token.slice(1).toLowerCase()
}

function quantBits(quant) {
  const match = /^(IQ|Q|INT|FP|BF|F)(\d+)/i.exec(quant)
  return match ? Number(match[2]) : null
}

function proprietaryName(id) {
  return id.replace(/-\d{8}$/, '').replace(/(\d)-(?=\d)/g, '$1.')
    .split('-')
    .map(word => word.toLowerCase() === 'gpt' ? 'GPT'
      : word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(' ').replace('GPT ', 'GPT-')
}

export function describeModel(id) {
  const raw = typeof id === 'string' ? id.trim() : ''
  const empty = {name: raw, raw, descriptor: '', badge: '', title: '', local: false, open: false,
    quant: null, format: null, total: null, active: null}
  if (!raw) return empty
  if (!raw.includes('/') && PROPRIETARY.test(raw)) {
    return {...empty, name: proprietaryName(raw)}
  }

  const colon = raw.lastIndexOf(':')
  const tag = colon > 0 ? raw.slice(colon + 1) : ''
  const base = colon > 0 ? raw.slice(0, colon) : raw
  const slash = base.lastIndexOf('/')
  const namePart = (slash >= 0 ? base.slice(slash + 1) : base)
    .replace(/\.(?:gguf|bin|safetensors)$/i, '')

  let format = /\.(?:gguf)$/i.test(base.slice(slash + 1)) ? 'GGUF' : null
  let total = null, active = null
  const parts = []
  const candidates = []

  const visit = (segment, inTag, splitUnderscore = true) => {
    const upper = segment.toUpperCase()
    if (upper === 'GGUF' || upper === 'GGML') {
      format = format || upper
      return
    }
    if (QUANT.test(segment)) {
      candidates.push(segment)
      return
    }
    if (upper === 'UD') return
    let match = TOTAL_ACTIVE.exec(segment)
    if (match) {
      const isNew = !total || !active
      total = total || match[1] + 'B'
      active = active || 'A' + match[2] + 'B'
      if (!inTag || isNew) parts.push(match[1] + 'B', 'A' + match[2] + 'B')
      return
    }
    match = TOTAL.exec(segment)
    if (match) {
      const isNew = !total
      total = total || match[1] + 'B'
      if (!inTag || isNew) parts.push(match[1] + 'B')
      return
    }
    match = ACTIVE.exec(segment)
    if (match) {
      const isNew = !active
      active = active || 'A' + match[1] + 'B'
      if (!inTag || isNew) parts.push('A' + match[1] + 'B')
      return
    }
    if (splitUnderscore && segment.includes('_')) {
      for (const piece of segment.split('_').filter(Boolean)) visit(piece, inTag, false)
      return
    }
    if (inTag) return
    match = FAMILY_VERSION.exec(segment)
    if (match && FAMILY[match[1].toLowerCase()]) {
      parts.push(FAMILY[match[1].toLowerCase()], match[2])
      return
    }
    parts.push(titleToken(segment))
  }

  for (const segment of namePart.split('-').filter(Boolean)) visit(segment, false)
  if (tag) for (const segment of tag.split('-').filter(Boolean)) visit(segment, true)

  const preferred = candidates.find(c => /^IQ\d|^Q\d/i.test(c))
    || candidates.find(c => /^(INT|FP|BF|F)\d/i.test(c))
    || candidates.find(c => /^(AWQ|GPTQ)/i.test(c))
  const quant = preferred ? preferred.toUpperCase() : null
  const unslothDynamic = /(^|[-_])UD([-_]|$)/i.test(tag) || /(^|[-_])UD([-_]|$)/i.test(namePart)
  const intNote = !quant || /^Q\d|^IQ\d/i.test(quant)
    ? candidates.find(c => /^INT\d/i.test(c)) : null

  const local = Boolean(format || quant)
  const open = Boolean(quant || format || total || active)
  const quantPhrase = quant
    ? `${quantBits(quant) ? quantBits(quant) + '-bit ' : ''}${quant}`
      + `${unslothDynamic ? ' (Unsloth Dynamic)' : ''}${intNote ? ' (' + intNote.toUpperCase() + ')' : ''}`
      + ' quantization'
    : ''
  const sizePhrase = total
    ? `${total} parameters${active ? ', ' + active + ' active (MoE)' : ''}`
    : active ? `${active} active parameters (MoE)` : ''
  const head = local ? `Local${format ? ' ' + format : ''}` : open ? 'Open weights' : ''
  const descriptor = [head, sizePhrase, quantPhrase].filter(Boolean).join(' · ')
  const badge = local
    ? 'Local' + (format && quant ? ' · ' + format + ' ' + quant
        : quant ? ' · ' + quant : format ? ' · ' + format : '')
    : open ? 'Open weights' : ''

  return {
    // With no size, format or quantization to decode, keep the ID as reported.
    name: quant || format || total || active ? parts.join(' ') || raw : raw,
    raw,
    descriptor,
    badge,
    title: descriptor ? `${descriptor}\n${raw}` : '',
    local,
    open,
    quant,
    format,
    total,
    active
  }
}

export function modelName(id) {
  return describeModel(id).name
}

export function modelDescriptor(id) {
  return describeModel(id).descriptor
}
