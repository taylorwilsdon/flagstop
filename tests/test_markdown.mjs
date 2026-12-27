import test from 'node:test'
import assert from 'node:assert/strict'
import {markdown} from '../flagstop/web/markdown.mjs'

test('tables with optional outer pipes, escaped delimiters and alignment',()=>{
  for (const pipe of ['', '|']) {
    const html=markdown(['Name | Count',':--- | ---:', '**A**<br>`x\\|y` | 2']
      .map(row=>pipe+row+pipe).join('\n'))
    assert.match(html,/<div class="table-scroll"><table>/)
    assert.match(html,/<th scope="col" class="right">Count<\/th>/)
    assert.match(html,/<strong>A<\/strong><br>\s*<code>x\|y<\/code>/)
    assert.match(html,/<td class="right">2<\/td>/)
    assert.doesNotMatch(html,/style=/)
  }
})

test('web links support formatting, balanced punctuation and queries',()=>{
  const html=markdown('**[read `this`](https://example.org/a_(b)?x=1&y=2)** and https://example.org/c_(d).')
  assert.match(html,/<strong><a href="https:\/\/example.org\/a_\(b\)\?x=1&amp;y=2" target="_blank" rel="noopener noreferrer">read <code>this<\/code><\/a><\/strong>/)
  assert.match(html,/href="https:\/\/example.org\/c_\(d\)"[^>]*>[^<]+<\/a>\./)
})

test('images, HTML, local paths, unsafe schemes and fenced examples stay inert',()=>{
  const html=markdown('<img onerror="x"> ![alt](https://example.org/i) [x](javascript:alert(1)) [file](/demo/a)\n\n~~~md\nhttps://example.org\na|b\n---|---\n~~~')
  assert.doesNotMatch(html,/<(?:a |img|table|script)/)
  assert.match(html,/&lt;img/)
  assert.match(html,/<pre><code[^>]*>https:\/\/example.org/)
})
