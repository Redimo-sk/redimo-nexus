// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Attach author, destination and time to the same entry in both conversation views.
function chatEntry(parent, speaker, author, when) {
  const box=add(parent,'article');
  box.className='first-entry';
  box.dataset.speaker=speaker;
  const meta=add(box,'div');meta.className='first-entry-meta';
  if(when && Number.isFinite(when.valueOf())){
    const time=add(meta,'time',when.toLocaleString(document.documentElement.lang || 'sk',{dateStyle:'short',timeStyle:'short'}));
    time.dateTime=when.toISOString();
  }
  const sender=add(meta,'strong',author);sender.className='nx-chat-sender';sender.dataset.userContent='';
  return box;
}

function chatTime(value) {
  const utc=String(value || '').replace(' ','T');
  return new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(utc)?utc:utc+'Z');
}

// Keep the role available to assistive technology while the compact header gives
// the first recipient and its evidence mark the space normally used by the label.
function chatAddressLabel(line) {
  const name=line.firstElementChild;
  if(!name)return;
  const separator=name.nextSibling;
  const prefix=document.createElement('span');prefix.className='nx-to-prefix';
  name.before(prefix);prefix.append(name);
  if(separator?.nodeType===Node.TEXT_NODE && separator.textContent.trim()==='·')prefix.append(separator);
  line.addEventListener('focusin',event=>{
    const button=event.target.closest('button');
    if(!button || line.scrollWidth<=line.clientWidth)return;
    const frame=line.getBoundingClientRect(),target=button.getBoundingClientRect();
    const left=frame.left+line.clientLeft,right=left+line.clientWidth;
    // Scroll this list only. A partly visible next recipient must fit with its focus ring.
    const delta=target.left<left+3 ? target.left-left-3 : target.right>right-3 ? target.right-right+3 : 0;
    if(delta)line.scrollBy({left:delta,behavior:'instant'});
  });
}

function chatAddress(box, name) {
  const line=document.createElement('p');line.className='nx-message-address';
  box.querySelector('.first-entry-meta').prepend(line);
  add(line,'span','Adresát');line.append(' · ');
  add(line,'strong',name).dataset.userContent='';
  chatAddressLabel(line);
}

const savedChatReplies=new WeakMap();
function chatReply(parent,author,text){
  const reply=chatEntry(parent,'agent',author);
  chatAddress(reply,'CEO');
  const body=add(reply,'p',text);
  body.className='nx-manager-reply';body.dataset.userContent='';
  return reply;
}

function showChatRecipients(owner, row) {
  const delivery=row.manager_delivery;
  const hasReply=row.recipients?.length===1 && delivery?.state==='sent' && typeof delivery.reply==='string' && delivery.reply.trim();
  // Keep the delivery receipt on the outgoing entry. A stored reply is its own incoming entry.
  displayLocalRecipients(owner,hasReply?{...row,manager_delivery:{...delivery,reply:''}}:row);
  const address=owner.querySelector(':scope > .nx-message-address');
  if(address){chatAddressLabel(address);owner.querySelector('.first-entry-meta').prepend(address);}
  if(hasReply){
    const reply=chatReply(owner.parentNode,address.querySelector('strong').textContent,delivery.reply);
    savedChatReplies.set(owner,{provider:row.recipients[0],text:delivery.reply});
    const chip=address.querySelector('.nx-recipient');
    if(chip)recipientMark(chip,'answered');
    reply.dataset.eventId='reply-'+row.id;
  }
}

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
