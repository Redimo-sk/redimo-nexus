// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Provider replies are untrusted text. Only these locally created elements can be rendered.
function renderAgentMessage(parent, text) {
  const doc = parent.ownerDocument;
  const fragment = doc.createDocumentFragment();
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
  const fence = /^ {0,3}(`{3,}|~{3,})(.*)$/;
  const heading = /^ {0,3}(#{1,6})[ \t]+(.+)$/;
  const bullet = /^( *)([-*+]|\d{1,9}[.)])[ \t]+(.+)$/;
  parent.classList.add('agent-message');
  parent.setAttribute('data-user-content', '');

  function inline(target, value, depth = 0) {
    // Limit pattern matching on unusually long, unbroken model outputs.
    if (depth >= 3 || value.length > 8192) {
      target.append(value);
      return;
    }
    const token = /\\([\\`*_\[\]|])|(`+)([^`\n]+?)\2|\*\*(\S(?:.*?\S)?)\*\*|__(\S(?:.*?\S)?)__|\*([^*\s](?:[^*]*?[^*\s])?)\*|(?<!\w)_([^_\s](?:[^_]*?[^_\s])?)_(?!\w)/g;
    let end = 0;
    for (const match of value.matchAll(token)) {
      target.append(value.slice(end, match.index));
      if (match[1]) {
        target.append(match[1]);
      } else {
        const node = doc.createElement(match[2] ? 'code' : match[4] || match[5] ? 'strong' : 'em');
        if (match[2]) node.textContent = match[3];
        else inline(node, match[4] ?? match[5] ?? match[6] ?? match[7], depth + 1);
        target.append(node);
      }
      end = match.index + match[0].length;
    }
    target.append(value.slice(end));
  }

  function tableCells(line) {
    if (!line.includes('|')) return null;
    const cells = [];
    let cell = '', delimited = false;
    for (let k = 0; k < line.length; k++) {
      if (line[k] === '\\' && k + 1 < line.length) {
        cell += line[k] + line[++k];
      } else if (line[k] === '|') {
        cells.push(cell.trim());
        cell = '';
        delimited = true;
      } else {
        cell += line[k];
      }
    }
    if (!delimited) return null;
    cells.push(cell.trim());
    if (line.trimStart().startsWith('|')) cells.shift();
    if (!cells.at(-1)) cells.pop();
    return cells;
  }

  function tableHeader(index) {
    if (!lines[index + 1]?.includes('-')) return null;
    const cols = tableCells(lines[index]);
    const rules = tableCells(lines[index + 1]);
    return cols?.length && cols.length === rules?.length &&
      rules.every(rule => /^:?-{3,}:?$/.test(rule)) ? cols : null;
  }

  function row(section, values, isHeader) {
    const tr = section.insertRow();
    for (const val of values) {
      const cell = doc.createElement(isHeader ? 'th' : 'td');
      if (isHeader) cell.scope = 'col';
      inline(cell, val);
      tr.append(cell);
    }
  }

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const opening = fence.exec(line);
    if (opening) {
      const content = [];
      const close = new RegExp('^ {0,3}' + opening[1][0] + '{' + opening[1].length + ',}[ \\t]*$');
      i++;
      while (i < lines.length && !close.test(lines[i])) content.push(lines[i++]);
      if (i < lines.length) i++;
      const pre = doc.createElement('pre');
      const code = doc.createElement('code');
      code.textContent = content.join('\n');
      pre.append(code);
      fragment.append(pre);
      continue;
    }
    const title = heading.exec(line);
    if (title) {
      const h = doc.createElement('h' + Math.min(6, title[1].length + 2));
      inline(h, title[2]);
      fragment.append(h);
      i++;
      continue;
    }
    const cols = tableHeader(i);
    if (cols) {
      const wrap = doc.createElement('div');
      wrap.className = 'agent-message-table';
      const table = doc.createElement('table');
      row(table.createTHead(), cols, true);
      const body = table.createTBody();
      i += 2;
      while (i < lines.length) {
        const values = tableCells(lines[i]);
        if (!values || values.length !== cols.length) break;
        row(body, values, false);
        i++;
      }
      wrap.append(table);
      fragment.append(wrap);
      continue;
    }
    if (bullet.test(line)) {
      const stack = [];
      while (i < lines.length) {
        const item = bullet.exec(lines[i]);
        if (!item) break;
        const indent = item[1].length;
        const ordered = /^\d/.test(item[2]);
        while (stack.length && stack.at(-1).indent > indent) stack.pop();
        if (stack.length && stack.at(-1).indent === indent && stack.at(-1).ordered !== ordered) stack.pop();
        if (!stack.length || stack.at(-1).indent < indent) {
          const list = doc.createElement(ordered ? 'ol' : 'ul');
          if (ordered) list.start = parseInt(item[2], 10);
          (stack.at(-1)?.last || fragment).append(list);
          stack.push({list, indent, ordered});
        }
        const frame = stack.at(-1);
        frame.last = doc.createElement('li');
        inline(frame.last, item[3]);
        frame.list.append(frame.last);
        i++;
      }
      continue;
    }
    const p = doc.createElement('p');
    inline(p, line);
    i++;
    while (i < lines.length && lines[i].trim() && !fence.test(lines[i]) &&
           !heading.test(lines[i]) && !bullet.test(lines[i]) && !tableHeader(i)) {
      p.append(doc.createElement('br'));
      inline(p, lines[i++]);
    }
    fragment.append(p);
  }
  parent.append(fragment);
}
