// Run with: node --test tests/js/markdown.test.mjs   (also run by tests/test_chat_ui.py)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const md = require('../../app/static/markdown.js');

const ID = '11111111-2222-3333-4444-555555555555';

test('the same links are safe as on the server (app/core/links.py)', () => {
  for (const url of ['/', '/rocks', '/rocks?status=off_track&team=all', `/rocks?focus=${ID}`,
    `/vto?team=${ID}`, '/scorecards', `/scorecards/${ID}?measurable=${ID}&week=2`, `/users?focus=${ID}`]) {
    assert.equal(md.isSafeInternalUrl(url), true, url);
  }
  for (const url of ['', 'rocks', '//evil.example/rocks', 'https://evil.example/rocks',
    'http://localhost:8000/rocks', 'javascript:alert(1)', '/\\evil.example', '/rocks#frag', '/logout',
    '/login', '/settings', '/api/users', '/static/style.css', '/scorecards/not-a-uuid',
    `/scorecards/${ID}/measurables`, '/rocks/../logout', '/rocks\n', null, undefined, 5]) {
    assert.equal(md.isSafeInternalUrl(url), false, String(url));
  }
});

test('paragraphs, emphasis and code', () => {
  const [p] = md.parse('Two **rocks** are *on track* and `3` are _late_.');
  assert.equal(p.t, 'p');
  assert.deepEqual(p.c.map((n) => n.t), ['text', 'b', 'text', 'i', 'text', 'code', 'text', 'i', 'text']);
  assert.equal(md.parse('a\nb')[0].c.filter((n) => n.t === 'br').length, 1);
  assert.equal(md.parse('a\n\nb').length, 2);
  assert.deepEqual(md.parse('snake_case_name is fine')[0].c, [{ t: 'text', v: 'snake_case_name is fine' }]);
  assert.deepEqual(md.parse('2 * 3 * 4')[0].c, [{ t: 'text', v: '2 * 3 * 4' }]);
});

test('lists, headings, rules and fenced code', () => {
  const blocks = md.parse('# Title\n\n- one\n- two\n  wrapped\n\n3. three\n4. four\n\n---\n\n```\ncode **x**\n```');
  assert.deepEqual(blocks.map((b) => b.t), ['h', 'ul', 'ol', 'hr', 'code']);
  assert.equal(blocks[0].level, 3);
  assert.equal(blocks[1].items.length, 2);
  assert.equal(blocks[2].start, 3);
  assert.equal(blocks[4].text, 'code **x**');
  // An unfinished fence (still streaming) shows what there is so far.
  assert.equal(md.parse('```\npartial')[0].text, 'partial');
});

test('tables', () => {
  const [t] = md.parse('| Team | Rock |\n|---|---|\n| Alpha | one |\n| Bravo |');
  assert.equal(t.t, 'table');
  assert.equal(t.head.length, 2);
  assert.equal(t.rows.length, 2);
  assert.deepEqual(t.rows[0][0], [{ t: 'text', v: 'Alpha' }]);
  assert.equal(md.parse('a | b')[0].t, 'p');  // a pipe alone is not a table
});

test('links are kept only for our own pages', () => {
  const [p] = md.parse('See [the rocks](/rocks?status=off_track), [bad](https://evil.example), [js](javascript:alert(1)).');
  const links = p.c.filter((n) => n.t === 'a');
  assert.equal(links.length, 1);
  assert.equal(links[0].href, '/rocks?status=off_track');
  const text = p.c.filter((n) => n.t === 'text').map((n) => n.v).join('');
  assert.ok(text.includes('bad') && text.includes('js'));
  assert.ok(!text.includes('evil.example') && !text.includes('javascript'));
});

// A tiny stand-in for the DOM, to look at what render() builds.
function fakeDoc() {
  const node = (tag) => ({ tag, children: [], attrs: {}, textContent: '', className: '',
    appendChild(c) { this.children.push(c); return c; },
    setAttribute(k, v) { this.attrs[k] = v; } });
  return {
    createElement: node,
    createTextNode: (v) => ({ tag: '#text', text: v }),
    createDocumentFragment: () => node('#frag'),
  };
}
const walk = (n, f) => { f(n); (n.children || []).forEach((c) => walk(c, f)); };

test('markup in the text is shown, never interpreted', () => {
  const doc = fakeDoc();
  const frag = md.render(doc, '<img src=x onerror=alert(1)> <script>alert(2)</script> **ok**\n\n[x](/rocks)');
  const tags = []; const texts = [];
  walk(frag, (n) => { tags.push(n.tag); if (n.tag === '#text') texts.push(n.text); });
  assert.ok(!tags.includes('img') && !tags.includes('script'));
  assert.ok(texts.join('').includes('<img src=x onerror=alert(1)>'));
  assert.ok(tags.includes('strong') && tags.includes('a'));
  const a = []; walk(frag, (n) => { if (n.tag === 'a') a.push(n.attrs.href); });
  assert.deepEqual(a, ['/rocks']);
});

test('code is set as text, not parsed', () => {
  const doc = fakeDoc();
  const frag = md.render(doc, '`<b>x</b>`');
  const codes = []; walk(frag, (n) => { if (n.tag === 'code') codes.push(n.textContent); });
  assert.deepEqual(codes, ['<b>x</b>']);
});

test('empty and odd input does not throw', () => {
  for (const s of ['', null, undefined, '\n\n', '|', '```', '*', '**', '[', '[a](', '#', '- ', '1.']) {
    assert.doesNotThrow(() => md.render(fakeDoc(), s), String(s));
  }
});
