// A small, safe Markdown renderer for the chat assistant's answers.
//
// Safe by construction: it never builds HTML strings. parse() turns text into a plain
// tree, and render() creates DOM nodes with textContent, so nothing the model (or a note
// it quoted) says can inject markup or script. Links are kept only when they point at our
// own pages (isSafeInternalUrl, the same rule as app/core/links.py); anything else is shown
// as plain text. No images, no raw HTML.
//
// Supported: paragraphs, **bold**, *italic* / _italic_, `code`, fenced code, # headings,
// - / * / 1. lists (one level), | tables |, --- rules, [text](/our/page) links.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.ChatMarkdown = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  var SAFE_PATH = /^\/(?:|rocks|todos|issues|meetings|seats|users|teams|vto|activity|scorecards|scorecards\/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$/;

  // Mirrors is_safe_internal_url in app/core/links.py.
  function isSafeInternalUrl(url) {
    if (typeof url !== 'string' || url.charAt(0) !== '/' || url.indexOf('//') === 0) return false;
    if (url.indexOf('\\') !== -1) return false;
    for (var i = 0; i < url.length; i++) if (url.charCodeAt(i) < 32) return false;
    if (url.indexOf('#') !== -1) return false;
    var q = url.indexOf('?');
    var path = q === -1 ? url : url.slice(0, q);
    return SAFE_PATH.test(path);
  }

  // --- Inline --------------------------------------------------------------------
  function parseInline(src) {
    var out = [];
    var buf = '';
    var i = 0;
    function flush() { if (buf) { out.push({ t: 'text', v: buf }); buf = ''; } }
    while (i < src.length) {
      var ch = src.charAt(i);
      if (ch === '\\' && i + 1 < src.length && '\\`*_[]()#|'.indexOf(src.charAt(i + 1)) !== -1) {
        buf += src.charAt(i + 1); i += 2; continue;
      }
      if (ch === '`') {
        var end = src.indexOf('`', i + 1);
        if (end > i + 1) { flush(); out.push({ t: 'code', v: src.slice(i + 1, end) }); i = end + 1; continue; }
      }
      if ((ch === '*' && src.charAt(i + 1) === '*') || (ch === '_' && src.charAt(i + 1) === '_')) {
        var mark = ch + ch;
        var close = src.indexOf(mark, i + 2);
        if (close > i + 2) { flush(); out.push({ t: 'b', c: parseInline(src.slice(i + 2, close)) }); i = close + 2; continue; }
      }
      if (ch === '*' || (ch === '_' && (i === 0 || /\W/.test(src.charAt(i - 1))))) {
        var closeI = src.indexOf(ch, i + 1);
        if (closeI > i + 1 && !/\s/.test(src.charAt(i + 1)) && !/\s/.test(src.charAt(closeI - 1))) {
          flush(); out.push({ t: 'i', c: parseInline(src.slice(i + 1, closeI)) }); i = closeI + 1; continue;
        }
      }
      if (ch === '[') {
        var m = /^\[([^\]]+)\]\(([^)\s]+)\)/.exec(src.slice(i));
        if (m) {
          flush();
          if (isSafeInternalUrl(m[2])) out.push({ t: 'a', href: m[2], c: parseInline(m[1]) });
          else out.push({ t: 'text', v: m[1] });  // an unsafe link is just its words
          i += m[0].length; continue;
        }
      }
      buf += ch; i++;
    }
    flush();
    return out;
  }

  // --- Blocks --------------------------------------------------------------------
  function splitRow(line) {
    var s = line.trim();
    if (s.charAt(0) === '|') s = s.slice(1);
    if (s.charAt(s.length - 1) === '|') s = s.slice(0, -1);
    return s.split('|').map(function (c) { return c.trim(); });
  }
  var TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
  var UL = /^\s{0,3}[-*+]\s+(.*)$/;
  var OL = /^\s{0,3}(\d{1,3})[.)]\s+(.*)$/;

  function parse(text) {
    var lines = String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
    var blocks = [];
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (/^\s*$/.test(line)) { i++; continue; }

      var fence = /^\s*(```|~~~)/.exec(line);
      if (fence) {
        var code = [];
        i++;
        while (i < lines.length && lines[i].indexOf(fence[1]) === -1) { code.push(lines[i]); i++; }
        i++;  // closing fence (or the end of an unfinished block, while streaming)
        blocks.push({ t: 'code', text: code.join('\n') });
        continue;
      }
      var h = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
      if (h) { blocks.push({ t: 'h', level: Math.min(h[1].length + 2, 6), c: parseInline(h[2]) }); i++; continue; }
      if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { blocks.push({ t: 'hr' }); i++; continue; }

      if (line.indexOf('|') !== -1 && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1]) && lines[i + 1].indexOf('-') !== -1) {
        var head = splitRow(line).map(parseInline);
        var rows = [];
        i += 2;
        while (i < lines.length && lines[i].indexOf('|') !== -1 && !/^\s*$/.test(lines[i])) {
          rows.push(splitRow(lines[i]).map(parseInline)); i++;
        }
        blocks.push({ t: 'table', head: head, rows: rows });
        continue;
      }

      var ul = UL.exec(line), ol = OL.exec(line);
      if (ul || ol) {
        var ordered = !!ol, items = [], start = ol ? parseInt(ol[1], 10) : 1;
        while (i < lines.length) {
          var u = UL.exec(lines[i]), o = OL.exec(lines[i]);
          if (ordered ? o : u) { items.push(parseInline((ordered ? o[2] : u[1]).trim())); i++; }
          else if (/^\s{2,}\S/.test(lines[i]) && items.length) {  // a wrapped line of the item above
            items[items.length - 1] = items[items.length - 1].concat([{ t: 'text', v: ' ' }], parseInline(lines[i].trim())); i++;
          } else break;
        }
        blocks.push({ t: ordered ? 'ol' : 'ul', start: start, items: items });
        continue;
      }

      // Paragraph: consecutive lines that don't start another block.
      var para = [];
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*(```|~~~)/.test(lines[i]) &&
             !/^\s{0,3}#{1,6}\s/.test(lines[i]) && !UL.test(lines[i]) && !OL.test(lines[i])) {
        para.push(lines[i].trim()); i++;
      }
      if (!para.length) { para.push(lines[i].trim()); i++; }
      var inline = [];
      para.forEach(function (p, n) {
        if (n) inline.push({ t: 'br' });
        inline = inline.concat(parseInline(p));
      });
      blocks.push({ t: 'p', c: inline });
    }
    return blocks;
  }

  // --- DOM -----------------------------------------------------------------------
  function inlineNodes(doc, nodes) {
    var frag = doc.createDocumentFragment();
    nodes.forEach(function (n) {
      var el;
      if (n.t === 'text') el = doc.createTextNode(n.v);
      else if (n.t === 'br') el = doc.createElement('br');
      else if (n.t === 'code') { el = doc.createElement('code'); el.textContent = n.v; }
      else if (n.t === 'a') { el = doc.createElement('a'); el.setAttribute('href', n.href); el.appendChild(inlineNodes(doc, n.c)); }
      else { el = doc.createElement(n.t === 'b' ? 'strong' : 'em'); el.appendChild(inlineNodes(doc, n.c)); }
      frag.appendChild(el);
    });
    return frag;
  }

  function render(doc, text) {
    var frag = doc.createDocumentFragment();
    parse(text).forEach(function (b) {
      var el;
      if (b.t === 'p') { el = doc.createElement('p'); el.appendChild(inlineNodes(doc, b.c)); }
      else if (b.t === 'h') { el = doc.createElement('h' + b.level); el.appendChild(inlineNodes(doc, b.c)); }
      else if (b.t === 'hr') el = doc.createElement('hr');
      else if (b.t === 'code') { el = doc.createElement('pre'); var c = doc.createElement('code'); c.textContent = b.text; el.appendChild(c); }
      else if (b.t === 'ul' || b.t === 'ol') {
        el = doc.createElement(b.t);
        if (b.t === 'ol' && b.start !== 1) el.setAttribute('start', String(b.start));
        b.items.forEach(function (item) { var li = doc.createElement('li'); li.appendChild(inlineNodes(doc, item)); el.appendChild(li); });
      } else if (b.t === 'table') {
        el = doc.createElement('div'); el.className = 'chat-table-wrap';
        var table = doc.createElement('table'), thead = doc.createElement('thead'), tr = doc.createElement('tr');
        b.head.forEach(function (cell) { var th = doc.createElement('th'); th.appendChild(inlineNodes(doc, cell)); tr.appendChild(th); });
        thead.appendChild(tr); table.appendChild(thead);
        var tbody = doc.createElement('tbody');
        b.rows.forEach(function (row) {
          var r = doc.createElement('tr');
          b.head.forEach(function (_, n) { var td = doc.createElement('td'); td.appendChild(inlineNodes(doc, row[n] || [])); r.appendChild(td); });
          tbody.appendChild(r);
        });
        table.appendChild(tbody); el.appendChild(table);
      }
      if (el) frag.appendChild(el);
    });
    return frag;
  }

  return { parse: parse, parseInline: parseInline, render: render, isSafeInternalUrl: isSafeInternalUrl };
});
