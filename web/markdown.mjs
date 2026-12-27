import MarkdownIt from './vendor/markdown-it.mjs'

const md = new MarkdownIt({html:false, breaks:true, linkify:true})
md.linkify.set({fuzzyLink:false, fuzzyEmail:false})
const rules = md.renderer.rules
const escape = md.utils.escapeHtml

// Keep local file references readable without navigating to a dashboard URL.
rules.link_open = (tokens,i,options,env,renderer) => {
  const token = tokens[i]
  const href = token.attrGet('href')
  env.webLink = false
  if (/^https?:\/\//i.test(href)) {
    try { env.webLink = !!new URL(href).hostname } catch {}
  }
  if (!env.webLink) return `<span title="${escape(href)}">`
  token.attrSet('target','_blank')
  token.attrSet('rel','noopener noreferrer')
  return renderer.renderToken(tokens,i,options)
}
rules.link_close = (tokens,i,options,env) => env.webLink ? '</a>' : '</span>'
rules.image = (tokens,i,options,env,renderer) =>
  escape(renderer.renderInlineAsText(tokens[i].children,options,env))

// Allow the line breaks agents often use in table cells. All other HTML stays text.
md.inline.ruler.before('html_inline','line_break',(state,silent)=>{
  if (state.src[state.pos] !== '<') return false
  const match = /^<br\s*\/?>/i.exec(state.src.slice(state.pos))
  if (!match) return false
  if (!silent) state.push('hardbreak','br',0)
  state.pos += match[0].length
  return true
})

rules.table_open = () => '<div class="table-scroll"><table>'
rules.table_close = () => '</table></div>'
// The dashboard CSP blocks inline styles, including markdown-it's alignment.
rules.th_open = rules.td_open = (tokens,i) => {
  const token = tokens[i]
  const align = token.attrGet('style')?.split(':')[1]
  const cls = align === 'right' || align === 'center' ? ` class="${align}"` : ''
  return token.tag === 'th' ? `<th scope="col"${cls}>` : `<td${cls}>`
}

export function markdown(text) {
  return md.render(text)
}
