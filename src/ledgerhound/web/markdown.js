// Safe markdown for model answers: builds DOM nodes, never parses HTML.
// Supports paragraphs, line breaks, bullet and numbered lists, tables, ### headings, **bold**, and `code`.
// Anything else stays literal text. Shared by the web app and the eval labeling tool, so people rate
// answers exactly as the product shows them.
"use strict";

(function (global) {
  function node(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function inline(text) {
    const out = [];
    for (const part of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
      if (!part) continue;
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) out.push(node("strong", null, part.slice(2, -2)));
      else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) out.push(node("code", null, part.slice(1, -1)));
      else out.push(document.createTextNode(part));
    }
    return out;
  }

  const isTableRow = (l) => /^\s*\|.*\|\s*$/.test(l);
  const isSeparator = (l) => /^\s*\|(\s*:?-{3,}:?\s*\|)+\s*$/.test(l);
  const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  const bullet = /^\s*[-*] +/;
  const numbered = /^\s*\d+[.)] +/;

  function table(lines) {
    const t = node("table", "md-table");
    const body = node("tbody");
    lines.forEach((line, i) => {
      if (isSeparator(line)) return;
      const header = i === 0 && lines.length > 1 && isSeparator(lines[1]);
      const tr = node("tr");
      for (const c of cells(line)) {
        const td = node(header ? "th" : "td");
        td.append(...inline(c));
        tr.append(td);
      }
      if (header) { const head = node("thead"); head.append(tr); t.append(head); } else body.append(tr);
    });
    t.append(body);
    return t;
  }

  function list(lines, pattern, tag) {
    const l = node(tag);
    for (const line of lines) {
      if (pattern.test(line)) { const li = node("li"); li.append(...inline(line.replace(pattern, ""))); l.append(li); }
      else if (l.lastChild) l.lastChild.append(document.createTextNode(" " + line.trim())); // wrapped continuation
    }
    return l;
  }

  function renderMarkdown(text) {
    const out = [];
    const lines = String(text).replace(/\r\n/g, "\n").split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      const take = (test) => { const block = []; while (i < lines.length && lines[i].trim() && test(lines[i])) block.push(lines[i++]); return block; };
      if (isTableRow(line)) { out.push(table(take(isTableRow))); continue; }
      if (bullet.test(line)) { out.push(list(take((l) => bullet.test(l) || /^\s{2,}\S/.test(l)), bullet, "ul")); continue; }
      if (numbered.test(line)) { out.push(list(take((l) => numbered.test(l) || /^\s{2,}\S/.test(l)), numbered, "ol")); continue; }
      const h = /^#{1,4}\s+(.*)$/.exec(line);
      if (h) { const hn = node("p", "md-heading"); hn.append(...inline(h[1])); out.push(hn); i++; continue; }
      const para = take((l) => !isTableRow(l) && !bullet.test(l) && !numbered.test(l) && !/^#{1,4}\s/.test(l));
      const p = node("p");
      para.forEach((l, j) => { if (j) p.append(node("br")); p.append(...inline(l)); });
      out.push(p);
    }
    return out;
  }

  global.renderMarkdown = renderMarkdown;
})(globalThis);
