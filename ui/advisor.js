/* «Что это за файл?»: оценка советчика карточками и разговор о файле после неё.
   Читает и оценивает программа (contents.py, advisor.py, filechat.py), здесь это рисуется. Сам разговор обычный: лента,
   голос, снимки и правка общие (index.html), своё у него карточка вверху и файлы, приложенные к вопросу. */
const ADV = {job: null, items: [], res: [], token: null, wait: null};
const VTITLE = {delete_ok: 'Смело удаляй', quarantine: 'Можно, но через карантин', keep: 'Лучше не трогать', never: 'Ни в коем случае'};
const nameOf = it => (it.is_dir ? '📁 ' : '📄 ') + it.name;
const many = (n, one, few, lots) => fmtInt(n) + ' ' + plural(n || 0, one, few, lots).split(' ').slice(1).join(' ');

/* ---------- окно советчика ---------- */
function openAdv(){ $('#adv').classList.add('open'); closeCleanMenu(); advLook(); if (!ADV.items.length) $('#advSum').hidden = true; }
function hideAdv(){ $('#adv').classList.remove('open'); if ($('#adv').classList.contains('over')) SWF.back(); }
async function closeAdv(){ hideAdv(); ADV.wait = null; if (ADV.job && api()) await api().adv_stop(ADV.job); }
$('#advClose').onclick = closeAdv;
$('#adv').addEventListener('click', e => { if (e.target.id === 'adv') closeAdv(); });
async function advPick(kind){
  const r = await api().clean_pick(kind);
  if (r.error){ toast(r.error, 5000); return; }
  if (r.paths && r.paths.length) advStart(r.paths);
}
$('#advFile').onclick = () => advPick('file');
$('#advDir').onclick = () => advPick('folder');
app.advOpen = paths => { openAdv(); advStart(paths); };

// что увидит нейросеть: только список или ещё и содержимое. Пока не выбрано, оценка ждёт
function advLook(){
  const mode = S.info.advisor_content || '';
  $('#advLook').classList.toggle('ask', !mode);
  $('#advLookTitle').textContent = mode ? 'Что увидит нейросеть' : (ADV.wait ? 'Выбрано: ' + (ADV.wait.length === 1 ? '«' + ADV.wait[0].split(/[\\/]/).filter(Boolean).pop() + '»' : many(ADV.wait.length, 'файл', 'файла', 'файлов'))
    + '. Реши, что показать нейросети, и я начну. ' : 'Сначала реши, что показывать нейросети. ') + 'Спрошу один раз, поменять можно здесь же.';
  document.querySelectorAll('#advLook [data-look]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.look === mode)));
}
document.querySelectorAll('#advLook [data-look]').forEach(b => b.onclick = async () => {
  const was = S.info.advisor_content, r = await api().adv_content(b.dataset.look);
  S.info.advisor_content = r.mode; advLook();
  if (ADV.wait){ const p = ADV.wait; ADV.wait = null; advStart(p); }
  else if (was && was !== r.mode) toast('Со следующей оценки: ' + (r.mode === 'all' ? 'список и содержимое' : 'только список'));
});

async function advStart(paths){
  if (!api()) return;
  if (!S.info.advisor_content){ ADV.wait = paths; advLook(); $('#adv').scrollTop = 0; return; }
  if (paths.length > 15) toast('Разберу первые 15: так быстрее и дешевле.', 4000);
  if (ADV.job) await api().adv_stop(ADV.job);
  const r = await api().adv_start(paths.slice(0, 15));
  if (r.error){ toast(r.error, 5000); return; }
  Object.assign(ADV, {job: r.job, items: r.items, res: r.items.map(() => null), token: r.token});
  advRender();
}
app.advItem = (job, i, r) => {
  if (job !== ADV.job || !ADV.items[i]) return;
  if (r.size != null){  // настоящий размер из досье (у запрещённого места проверка его не считала)
    Object.assign(ADV.items[i], {size: r.size, files: r.files, size_partial: !!r.size_partial, measured: true});
  }
  if (r.state) ADV.res[i] = Object.assign({}, ADV.res[i] || {}, {state: r.state});
  else ADV.res[i] = r;
  advRenderOne(i); advSummary();
};
function advSummary(){
  const box = $('#advSum'); box.innerHTML = '';
  box.hidden = ADV.items.length < 2;
  ADV.items.forEach((it, i) => {
    const r = ADV.res[i], v = !it.ok ? 'never' : r && r.final ? r.final.verdict : '';
    const row = document.createElement('button'); row.type = 'button'; row.className = 'asrow';
    row.append(el('b', '', nameOf(it)), el('span', 'vtag' + (v ? ' ' + v : ''), v ? VTITLE[v] : (r && r.error ? 'ошибка' : 'думаю…')));
    row.onclick = () => { const c = document.querySelector('#advList .acard[data-i="' + i + '"]'); c && c.scrollIntoView({behavior: 'smooth', block: 'start'}); };
    box.appendChild(row);
  });
  if (ADV.items.length > 1 && ADV.res.every(r => r && !r.state)){
    const b = el('button', 'btn', '💬 Обсудить всё вместе'); b.type = 'button'; b.onclick = () => fileChat(null); box.appendChild(b);
  }
}
function advRender(){
  const list = $('#advList'); list.innerHTML = '';
  ADV.items.forEach((it, i) => { const c = document.createElement('div'); c.className = 'acard'; c.dataset.i = i; list.appendChild(c); advRenderOne(i); });
  advSummary();
}

/* ---------- карточка: одинаковая в окне советчика и вверху разговора ---------- */
function points(title, list, cls){
  const box = el('div', 'apoints' + (cls ? ' ' + cls : '')), ul = el('ul');
  box.append(el('b', '', title), ul); list.forEach(x => ul.append(el('li', '', x)));
  return box;
}
function seenText(it, s){  // что именно видела нейросеть
  if (!s) return '';
  if (!it.is_dir || s.files === undefined) return s.content ? 'Нейросеть видела и содержимое' : 'Нейросеть видела только сведения о файле';
  const out = [!s.files ? 'пустую папку' : s.named >= s.files ? (s.files === 1 ? 'единственный файл по имени' : 'все ' + many(s.files, 'файл', 'файла', 'файлов') + ' по именам')
    : fmtInt(s.named) + ' из ' + many(s.files, 'файла', 'файлов', 'файлов') + ' по именам, остальные сводкой'];
  if (s.pieces) out.push(many(s.pieces, 'документ', 'документа', 'документов') + (s.whole >= s.pieces ? ' целиком' : ', у длинных только начало'));
  if (s.pictures) out.push(many(s.pictures, 'картинку', 'картинки', 'картинок') + (s.all_pictures > s.pictures ? ' из ' + fmtInt(s.all_pictures) : ''));
  if (s.files && !s.content) out.push('без содержимого');
  return 'Нейросеть видела: ' + out.join(', ') + (s.secret ? '. Похожее на личное не показано: ' + many(s.secret, 'файл', 'файла', 'файлов') : '')
    + (s.full === false ? '. Папка очень большая, до самой глубины обзор не дошёл' : '');
}
function advFill(c, it, r){
  c.append(el('div', 'an', nameOf(it)));
  const size = (!it.ok && !it.measured && it.size_partial === undefined) ? 'размер считается…'  // запрещённое место: размер считает досье
    : (it.size_partial ? 'не меньше ' : '') + bytesText(it.size) + (it.is_dir ? ', ' + (it.size_partial ? 'больше ' : '')
      + plural(it.files || 0, 'файл', 'файла', 'файлов') : '');
  c.append(el('div', 'am', [it.folder, size].filter(Boolean).join(' · ')));
  if (!it.ok){
    c.append(el('span', 'vplate never', VTITLE.never), el('div', 'abad', 'Модуль безопасности: ' + it.reason));
    if (it.advice) c.append(el('div', 'awarn', it.advice));
  }
  if (r.state || (!r.final && !r.error)){
    const p = el('span', 'vplate wait'); p.innerHTML = '<span class="athink"></span>';
    p.append({looking: it.is_dir ? 'Заглядываю в папку…' : 'Читаю файл…', thinking: 'Советчик думает…'}[r.state] || 'Собираю досье…');
    c.append(p); return;
  }
  if (r.error) c.append(el('div', 'abad', r.error));
  (r.notes || []).forEach(n => c.append(el('div', 'awarn', n)));  // например, ответила основная модель
  const a = r.advice, g = r.guard, f = r.final;
  if (!a || !f) return;
  if (it.ok) c.append(el('span', 'vplate ' + f.verdict, f.title));
  const say = (h, t) => { if (!t) return; const p = el('p'); p.append(el('b', '', h), t); c.append(p); };
  say('Что это', a.what_is_it);
  if ((a.inside || []).length) c.append(points('Что внутри', a.inside));
  say('Почему оно здесь', a.why_here); say('Если удалить', a.if_deleted);
  if ((a.save_first || []).length) c.append(points('Сначала сохрани', a.save_first, 'save'));
  c.append(el('div', 'am say', 'Советчик: ' + VTITLE[a.verdict] + ', уверенность ' + Math.round(a.confidence * 100) + '%'));
  if (g){
    const box = el('div', 'ag');
    box.append(el('div', '', 'Подстраховщик: ' + (g.agree && g.verdict === a.verdict ? 'согласен' : 'думает иначе, «' + VTITLE[g.verdict] + '»')
      + ', уверенность ' + Math.round(g.confidence * 100) + '%'));
    if (g.issues.length){ const ul = el('ul'); g.issues.forEach(x => ul.append(el('li', '', x))); box.append(ul); }
    c.append(box);
  }
  if (f.disagree) c.append(el('div', 'awarn', 'Мнения разошлись, поэтому итог по более осторожному.'));
  if (f.low_confidence) c.append(el('div', 'awarn', 'Обе модели не уверены, поэтому удалить не предлагаю. Можно показать содержимое или поговорить об этом.'));
  if (it.locked && it.locked.length) c.append(el('div', 'abad', 'Сейчас открыт: ' + it.locked.join(', ') + '.'));
}
function advButtons(c, it, r, after){  // after(итог): убрали этот файл или передумали
  const acts = el('div', 'aacts'), f = r.final, a = r.advice;
  acts.add = (text, fn, cls) => { const b = el('button', 'btn' + (cls ? ' ' + cls : ''), text); b.type = 'button'; b.onclick = fn; acts.append(b); return b; };
  if (f && !r.state && it.ok && S.info.cleanup !== false && !c.classList.contains('done')){
    if (f.can_trash && it.can_trash) acts.add('В Корзину', () => advAct(it, 'trash', after));
    if (f.can_quarantine && it.can_quarantine) acts.add('В карантин', () => advAct(it, 'quarantine', after), f.verdict === 'quarantine' ? 'hl' : '');
  }
  acts.add('Открыть папку', () => api().clean_reveal(it.real || it.path));
  if (a && !r.state) acts.add('🔊', () => api().adv_speak([f.title, a.what_is_it, a.why_here, a.if_deleted, (a.save_first || []).length ? 'Сначала сохрани: ' + a.save_first.join('; ') : '']
    .filter(Boolean).join('. ')).then(x => x && x.error && toast(x.error, 4000))).title = 'Прочитать вслух';
  c.append(acts);
  return acts;
}
function sentBox(sent, note){  // «Что отправлено»: ровно тот текст и те картинки, что ушли нейросети
  const d = el('details'); d.append(el('summary', '', 'Что отправлено' + (note || '')));
  (sent.pics || []).forEach(p => { const im = document.createElement('img'); im.src = p.url; im.title = p.label; im.className = 'asheet'; im.onclick = () => openImg(p.url); d.append(im); });
  d.append(el('pre', '', sent.text));
  return d;
}
function advRenderOne(i){
  const c = document.querySelector('#advList .acard[data-i="' + i + '"]'); if (!c) return;
  const it = ADV.items[i], r = ADV.res[i] || {}, talk = c.querySelector('.atalk input'), draft = talk ? talk.value : ''; c.innerHTML = '';
  advFill(c, it, r);
  const ready = (r.final || r.error) && !r.state;
  const acts = advButtons(c, it, r, res => { if (res && res.done){ c.classList.add('done'); advRenderOne(i); } $('#adv').classList.add('open'); });
  if (!ready) return;
  if (it.ok && !(r.seen && r.seen.content)) acts.add('Показать ИИ содержимое', () => advMore(i), r.advice && r.advice.need_content ? 'hl' : '');
  const form = el('form', 'atalk'), inp = el('input'), go = el('button', 'btn primary', 'Обсудить');
  inp.placeholder = it.is_dir ? 'Спроси про эту папку…' : 'Спроси про этот файл…'; inp.value = draft; inp.setAttribute('aria-label', inp.placeholder);
  form.title = 'Откроется обычный чат: нейросеть уже знает всё, что на карточке'; form.append(inp, go);
  form.onsubmit = async e => { e.preventDefault(); const q = inp.value.trim(); if (await fileChat(i, q)) inp.value = ''; };
  c.append(form);
  const seen = seenText(it, r.seen);
  if (seen) c.append(el('div', 'aspent', seen + '.'));
  if (r.spent && (r.spent.in || r.spent.out)) c.append(el('div', 'aspent', 'Ушло токенов: ' + (r.spent.in + r.spent.out)
    + (r.spent.cost != null ? ', примерно ' + String(r.spent.cost.toFixed(r.spent.cost < 1 ? 3 : 2)).replace('.', ',') + ' ' + r.spent.currency : '')));
  if (r.sent) c.append(sentBox(r.sent));
}
async function advMore(i){
  const r = await api().adv_more(ADV.job, i);
  if (r.error) toast(r.error, 6000);
}
async function advAct(it, action, after){
  const plan = await api().clean_check([it.real || it.path]);  // свежая проверка: с разбора могло пройти время
  if (plan.error){ toast(plan.error, 5000); return; }
  CLEAN.after = after;
  showAsk(plan);
  if (action === 'quarantine'){ CLEAN.only = 'quarantine'; askButtons(); }
}

/* ---------- разговор о файле ---------- */
async function fileChat(i, question){  // i: какая карточка, null: обо всех сразу. Ответ: удалось ли перейти в разговор
  if (S.busy){ toast('Подожди, пока я договорю'); return false; }
  const r = await api().adv_chat(ADV.job, i);
  if (r.error){ toast(r.error, 5000); return false; }
  hideAdv(); if ($('#swipe').classList.contains('open')){ closeSwipe(); toast('Свайпалка закрыта, пометки сохранены', 3000); }
  enterFile(r.chat);
  if (question) send(question);
  return true;
}
const fileKey = () => 'file:' + S.file.title + S.file.sent.text;
function enterFile(chat){
  leaveSpace(); keepDraft('chat');
  S.space = 'file'; S.file = chat.file; document.body.dataset.space = 'file';
  takeDraft(fileKey());
  const one = S.file.subjects.length === 1 ? S.file.subjects[0] : null, f = one && one.result.final;
  $('#fName').textContent = S.file.title;
  $('#fMeta').textContent = one ? (!one.item.ok ? VTITLE.never : f ? f.title : '') : '';
  $('#fbar').hidden = false;
  $('#fCards').hidden = !S.info.cleanup;
  input.placeholder = 'Спроси об этом…';
  renderStanding(); renderChat(chat); log.scrollTop = chat.messages.length ? log.scrollHeight : 0;
  input.focus();
}
function fileTop(){  // вверху ленты карточка с оценкой: она не сообщение, её не удалить и не править
  const box = el('div', 'fcards'), all = S.file.subjects;
  all.forEach(s => {
    const c = el('div', 'acard'), it = Object.assign({}, s.item, {measured: true}), r = s.result;
    advFill(c, it, r);
    advButtons(c, it, r, res => { if (res && res.done){ c.classList.add('done'); c.querySelectorAll('.aacts .btn').forEach(b => /^В /.test(b.textContent) && b.remove()); toast('Готово'); } });
    const seen = seenText(it, r.seen);
    if (seen) c.append(el('div', 'aspent', seen + '.'));
    if (all.length > 1){  // несколько файлов: карточки свёрнуты, чтобы до разговора было недалеко
      const d = el('details', 'fcard'), h = el('summary'), v = !it.ok ? 'never' : r.final ? r.final.verdict : '';
      h.append(el('b', '', nameOf(it)), el('span', 'vtag ' + v, v ? VTITLE[v] : 'без оценки')); d.append(h, c); box.append(d);
    } else box.append(c);
  });
  const sent = S.file.sent, n = Math.round((sent.text.length / 2.6 + (sent.pics || []).length * 1500) / 100) * 100;
  (all.length === 1 ? box.firstChild : box).append(sentBox(sent, ', примерно ' + fmtTokens(n) + ' с каждым вопросом'));
  return box;
}
const TIPS = {dir: ['Расскажи подробнее, что здесь лежит', 'Что отсюда точно можно убрать?', 'Есть ли здесь моё, чего больше нигде нет?'],
              file: ['Объясни простыми словами, что внутри', 'Он ещё нужен какой-нибудь программе?', 'Чем его открыть?'],
              all: ['Чем они отличаются?', 'Какой из них самый новый и полный?', 'Что из этого оставить?']};
function fileEmpty(){
  const d = el('div', 'empty ftips'), one = S.file.subjects.length === 1 && S.file.subjects[0]; d.id = 'empty';
  d.append(el('p', '', 'Спрашивай что угодно, как в обычном чате. Файл для подробного разбора можно приложить скрепкой внизу или перетащить сюда.'));
  TIPS[!one ? 'all' : one.is_dir ? 'dir' : 'file'].forEach(t => { const b = el('button', 'btn', t); b.type = 'button'; b.onclick = () => { if (!S.busy) send(t); }; d.append(b); });
  return d;
}
$('#fTitle').onclick = () => { log.scrollTo({top: 0, behavior: 'smooth'}); };
$('#fBack').onclick = backToChat;
$('#fCards').onclick = openAdv;

/* ---------- файлы, приложенные к вопросу ---------- */
function fileChip(f){  // значок или картинка, имя и что это
  const c = el('div', 'fchip' + (f.warn ? ' warn' : '')), t = el('span');
  c.title = [f.warn, f.note, f.path].filter(Boolean).join('\n');
  if (f.pics && f.pics.length){ const im = document.createElement('img'); im.src = f.pics[0].url; im.alt = ''; im.onclick = () => openImg(f.pics[0].url); c.append(im); }
  else c.append(el('i', '', f.icon || '📄'));
  t.append(el('b', '', f.name), el('small', '', f.warn ? 'похоже на личное, проверь' : [f.type, bytesText(f.size)].filter(Boolean).join(' · ')));
  c.append(t); return c;
}
const lookText = files => files.length === 1 ? 'Посмотри, что в этом файле.' : 'Посмотри, что в этих файлах.';
async function reading(ask){  // пока программа читает файл, внизу видно, что она занята
  S.reading = true; renderAtts();
  try { return await ask(); } catch (e) { return {error: 'Не получилось прочитать: ' + e}; }
  finally { S.reading = false; renderAtts(); }
}
function takeFiles(r){
  if (r && r.error) toast(r.error, 6000);
  const files = (r && r.files) || [];
  S.files.push(...files); renderAtts();
  return files;
}
app.fileAttach = async paths => {
  if (S.space !== 'file' || !paths.length) return;
  if (takeFiles(await reading(() => api().file_attach(paths))).length) input.focus();
};
$('#bClip').onclick = async () => {
  if (!api() || S.reading) return;
  const r = await api().file_pick();
  if (r.error) toast(r.error, 5000); else if ((r.paths || []).length) app.fileAttach(r.paths);
};
async function showInside(card){  // нейросеть попросила показать файл из папки: одно нажатие, и он уходит следующим сообщением
  const run = card.querySelector('.airun'), res = card.querySelector('.aires');
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  if (S.space !== 'file' || S.reading) return;
  run.disabled = true; run.textContent = 'Читаю…'; res.textContent = '';
  const r = await reading(() => api().file_inside(JSON.parse(card.dataset.files)));
  const files = takeFiles(r);
  if (!files.length){ run.disabled = false; run.textContent = 'Показать'; res.className = 'aires bad'; res.textContent = (r && r.error) || 'Прочитать не получилось.'; return; }
  run.textContent = 'Показано';
  send('Показываю: ' + files.map(f => f.name).join(', ') + '.');
}
