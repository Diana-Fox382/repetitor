/* Переводчик: свой разговор, где на снимок приходит та же картинка с русским текстом. Рисует программа (translator.py), здесь
   кнопка под полем ввода, лента с картинками, сравнение с оригиналом и раздел в настройках. Ввод, снимки, правка и история
   общие с обычным чатом (index.html). */
const T = {who: {state: '', model: '', reply: 'picture'}, t0: 0, timer: 0, redo: null};
Object.assign(ACT_ICONS, {
  pcopy: ACT_ICONS.copy,
  psave: '<svg class="i" viewBox="0 0 24 24"><path d="M12 4.5v10M7.8 10.6L12 14.8l4.2-4.2"/><path d="M5 18.8h14"/></svg>',
  popen: '<svg class="i" viewBox="0 0 24 24"><path d="M13.5 5H19v5.5M18.6 5.4L11.5 12.5"/><path d="M18 14v3.5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h3.5"/></svg>',
});
Object.assign(ACT_TITLES, {pcopy: 'Скопировать картинку', psave: 'Сохранить картинку в файл', popen: 'Открыть крупно, в просмотрщике Windows'});
const PIC_ACTS = ['pcopy', 'psave', 'popen', 'regen', 'del'];

/* ---------- войти и выйти ---------- */
app.painter = who => {  // кто рисует и чем отвечать: приходит при запуске, после поиска и после настроек
  Object.assign(T.who, who || {});
  $('#bTr').hidden = false;
  const s = T.who, meta = $('#tMeta');
  meta.textContent = s.state === 'ready' ? 'рисует ' + s.model.split('/').pop() : s.state === 'search' ? 'ищу, чем рисовать…' : s.state === 'none' ? 'нужен ключ для картинок' : '';
  meta.classList.toggle('bad', s.state === 'none');
  document.querySelectorAll('#trMode button').forEach(b => b.setAttribute('aria-checked', String(b.dataset.reply === s.reply)));
  if (S.space !== 'translate') return;
  trPlaceholder();
  const need = $('#empty .trneed');
  if (!!need !== (s.state === 'none')) { const e = $('#empty'); if (e){ e.replaceWith(trEmpty()); applyHint(); } }
};
const trPlaceholder = () => { input.placeholder = T.who.reply === 'text' ? 'Вставь текст или спроси…' : log.querySelector('.trpic') ? 'Новый снимок или правка…' : 'Снимок или текст…'; };
function enterTranslator(chat, atts){
  leaveSpace(); keepDraft('chat');
  S.space = 'translate'; document.body.dataset.space = 'translate';
  takeDraft('translate');
  if (atts && atts.length){ S.atts.push(...atts); renderAtts(); }
  $('#tbar').hidden = false;
  closeRate(); renderStanding(); renderChat(chat); app.painter();
  input.focus();
}
$('#bTr').onclick = async () => {
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  if (!api()) return;
  const moved = S.atts;  // снимок, приложенный к вопросу, идёт с ней: чаще всего его и хотят перевести
  const r = await api().translator_open(moved.map(a => a.id));
  if (r && r.error){ toast(r.error, 4000); return; }
  if (r.translator) Object.assign(T.who, r.translator);
  S.atts = [];
  enterTranslator(r.chat, r.atts);
};
$('#tBack').onclick = backToChat;
$('#tSet').onclick = $('#tTitle').onclick = () => { void openSettings(false, '#sTrHead'); };
document.querySelectorAll('#trMode button').forEach(b => b.onclick = async () => {
  app.painter({reply: b.dataset.reply});  // видно сразу, а программа запомнит
  if (api()) app.painter(await api().translator_reply(b.dataset.reply));
  input.focus();
});

function trEmpty(){  // чистый лист: что сюда можно прислать, а если рисовать нечем, то что для этого нужно
  const d = el('div', 'empty'); d.id = 'empty';
  const none = T.who.state === 'none';
  d.innerHTML = '<h2>Пришли снимок, верну его на русском</h2>'
    + '<p>Нажми <span class="kbd" data-hotkey>F9</span> в любой программе или вставь картинку через <span class="kbd">Ctrl</span>+<span class="kbd">V</span>, потом <span class="nowrap"><span class="kbd">Enter</span>.</span> Язык указывать не нужно.</p>'
    + (none ? '' : '<p>Нужен только кусочек страницы? Нажми <span class="nowrap"><span class="kbd">Win</span>+<span class="kbd">Shift</span>+<span class="kbd">S</span>,</span> выдели его и вставь сюда: он выйдет чётче.</p>')
    + '<p>Просто текст на любом языке я тоже переведу.</p>';
  if (none){
    const need = el('div', 'trneed'), row = el('div');
    need.append(el('p', '', 'Чтобы вернуть картинку, нужна модель, которая рисует, например GPT Image. На твоих ключах такой не нашлось. Добавь ключ для картинок или переводи пока словами.'), row);
    const go = el('button', 'btn primary', 'Добавить ключ'), words = el('button', 'btn', 'Переводить словами');
    go.type = words.type = 'button';
    go.onclick = $('#tSet').onclick; words.onclick = () => $('#trMode [data-reply=text]').click();
    row.append(go); if (T.who.reply !== 'text') row.append(words);
    d.querySelector('h2').after(need);
  }
  return d;
}

/* ---------- пока рисуется ---------- */
const clockText = sec => Math.floor(sec / 60) + ':' + String(Math.floor(sec % 60)).padStart(2, '0');
function trTick(){
  const c = document.querySelector('.trclock');
  if (!c){ clearInterval(T.timer); T.timer = 0; return; }
  c.textContent = clockText((performance.now() - T.t0) / 1000);
}
function trClock(say){
  say.innerHTML = 'Перевожу… <b class="trclock">0:00</b> <span class="trpart"></span>';
  T.t0 = performance.now(); clearInterval(T.timer); T.timer = setInterval(trTick, 500);
}
app.drawing = shots => {  // начали рисовать: вместо точек сам снимок
  if (!S.cur) return;
  const w = el('div', 'trwait'), row = el('div', 'trshots'), say = el('div', 'trsay');
  shots.forEach(a => { const f = el('div', 'trshot'), im = el('img'); im.src = a.url; im.alt = ''; f.append(im); row.append(f); });
  w.append(row, say); trClock(say);
  S.cur.replaceChildren(w); toBottom(true);
};
app.drawn = (n, total) => { const p = document.querySelector('.trpart'); if (p && total > 1) p.textContent = '· готово ' + n + ' из ' + total; };

/* ---------- готовые картинки ---------- */
function pictureCard(p){
  const box = el('div', 'trpic'), fig = el('figure', 'trfig' + (p.fits ? ' fits' : '')), now = el('img', 'now'), acts = el('div', 'trdo');
  box.dataset.pic = p.id;
  now.loading = 'lazy'; now.src = p.url; now.alt = 'Перевод'; now.width = p.w; now.height = p.h; now.style.height = 'auto';
  fig.append(now);
  if (p.from){
    const was = el('img', 'was'), flip = el('button', 'trflip', 'Оригинал');
    was.loading = 'lazy'; was.src = p.from.url; was.alt = 'Оригинал'; flip.type = 'button'; flip.title = 'Сравнить перевод с оригиналом';
    if (p.fits) was.style.height = '100%';
    flip.onclick = () => { flip.textContent = fig.classList.toggle('before') ? 'Перевод' : 'Оригинал'; };
    fig.append(was, flip);
  }
  fig.querySelectorAll('img').forEach(im => im.onclick = () => openImg(im.src));
  box.append(fig, acts);
  const add = (text, title, fn) => { const b = el('button', 'onscreen', text); b.type = 'button'; b.title = title; b.onclick = fn; acts.append(b); };
  if (p.screen) add('Показать на экране', 'Перевод ляжет поверх того же окна, а нажимать можно настоящие кнопки под ним', async () => {
    const r = await api().picture_show(p.id);
    if (r && r.error) toast(r.error, 6000); else if (r && r.ok) app.marksShown('tr:' + p.id, r.seconds);
  });
  if (p.finer > 1) add('Чётче, по частям', 'Страница большая, и мелкий текст мог поплыть. Разрежу её на части (' + p.finer + '), переведу каждую крупно и соберу обратно', () => sharpen(box.closest('.msg')));
  if (p.from) add('Текстом', 'Написать этот перевод словами: его можно скопировать', () => inWords([p.from]));
  return box;
}
function showPictures(m, x){  // ответ картинкой: в ленте сразу после рисования и при открытии из истории
  const body = m.querySelector('.body');
  body.innerHTML = '';
  if (!x.pictures.length) body.append(el('div', 'note', 'Картинок этого перевода уже нет.'));
  x.pictures.forEach(p => body.append(pictureCard(p)));
  if (x.note) body.append(el('div', 'note', x.note));
  const u = x.usage, tokens = u ? (u.in || 0) + (u.out || 0) : 0;
  if (u && S.info.show_cost !== false && (tokens || u.cost != null))
    body.append(el('div', 'cost', [u.pictures > 1 ? plural(u.pictures, 'картинка', 'картинки', 'картинок') : '', u.cost != null ? '≈ ' + fmtMoney(u.cost, u.currency) : '',
                                   tokens ? fmtTokens(tokens) : ''].filter(Boolean).join(' · ')));
  const old = m.querySelector(':scope > .acts'); if (old) old.remove();
  m.append(actsEl(x.pictures.length ? PIC_ACTS : ['regen', 'del'], false));
  trPlaceholder();
}
app.onDrawn = (turn, pictures, note, usage) => {
  if (!S.cur) return;
  const m = S.cur.closest('.msg'); m.dataset.turn = turn;
  showPictures(m, {pictures, note, usage});
  finish();
  m.querySelectorAll('.now').forEach(im => { im.onload = () => toBottom(); });
  toBottom(true);
};
async function sharpen(m){  // тот же снимок по частям: готовое встанет на место этой картинки
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  const r = await api().picture_parts(Number(m.dataset.turn));
  if (r && r.error){ toast(r.error, 5000); return; }
  const say = el('div', 'trsay');
  T.redo = {m, say}; S.busy = true; updateSend();
  m.querySelectorAll('.trfig').forEach(f => { f.classList.add('busy'); f.classList.remove('before'); });
  m.querySelectorAll('.trdo').forEach(d => { d.hidden = true; d.style.display = 'none'; });
  [...m.querySelectorAll('.trpic')].pop().after(say); trClock(say);
}
app.onSharper = (turn, r) => {
  const redo = T.redo, m = (redo && redo.m) || log.querySelector('.msg.ai[data-turn="' + turn + '"]'); T.redo = null;
  if (m && r.pictures) showPictures(m, r);
  else if (redo){
    redo.say.remove();
    m.querySelectorAll('.trfig').forEach(f => f.classList.remove('busy'));
    m.querySelectorAll('.trdo').forEach(d => { d.hidden = false; d.style.display = ''; });
    toast(r.error || 'Остановлено, прежний перевод остался.', r.error ? 6000 : 3000);
  }
  finish();
};
function inWords(atts){  // тот же снимок, но перевод словами
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  const was = T.who.reply;
  api().translator_reply('text').then(async () => {
    const text = input.value, own = S.atts; input.value = ''; S.atts = atts.slice();
    await send('Переведи текстом');
    input.value = text; S.atts = own; renderAtts(); autosize();  // недописанное остаётся
    app.painter(await api().translator_reply(was));
  });
}
function drawFix(box, m, fix){  // не нарисовалось: что с этим делать, видно прямо в ошибке
  const add = (text, fn) => { const b = el('button', '', text); b.type = 'button'; b.onclick = fn; box.append(b); };
  if (fix === 'setup') add('Настроить', $('#tSet').onclick);
  const um = m && prevUser(m), atts = (um && um._atts) || [];
  if (atts.length) add('Перевести текстом', () => { if (!S.busy){ m.remove(); um.remove(); inWords(atts); } });
}
log.addEventListener('click', e => {
  const b = e.target.closest('.act'), k = b && b.dataset.act;
  if (k !== 'pcopy' && k !== 'psave' && k !== 'popen') return;
  const m = b.closest('.msg'), all = [...m.querySelectorAll('.trpic')];
  // картинок несколько: берём ту, что видна лучше всего
  const mid = log.getBoundingClientRect(), far = c => { const r = c.getBoundingClientRect(); return Math.abs((r.top + r.bottom) / 2 - (mid.top + mid.bottom) / 2); };
  const card = all.sort((x, y) => far(x) - far(y))[0];
  if (card) pictureAct(k, card, b);
});
async function pictureAct(k, card, b){
  const id = card.dataset.pic, ok = () => { b.classList.add('done'); setTimeout(() => b.classList.remove('done'), 1200); };
  if (k === 'pcopy'){
    try {
      const im = card.querySelector('.now'), c = document.createElement('canvas');
      await im.decode(); c.width = im.naturalWidth; c.height = im.naturalHeight; c.getContext('2d').drawImage(im, 0, 0);
      const blob = new Promise(res => c.toBlob(res, 'image/png'));
      await navigator.clipboard.write([new ClipboardItem({'image/png': blob})]);
      toast('Картинка скопирована', 2000); ok();
    } catch (e) { toast('Не получилось скопировать. Сохрани картинку в файл кнопкой рядом.', 4500); }
    return;
  }
  const r = await (k === 'psave' ? api().picture_save(id) : api().picture_open(id));
  if (r && r.error) toast(r.error, 5000);
  else if (r && r.name){ toast('Сохранено: ' + r.name, 3000); ok(); }
}

/* ---------- раздел в настройках ---------- */
const TS = {on: false, token: 0, timer: 0, items: [], status: '', bad: false, hasKey: false};
const HAND = '?';  // «вписать ID вручную»
function fillPainter(s){
  TS.on = 'translator_connection' in s; TS.hasKey = !!s.translator_has_key; TS.items = [];
  if (!TS.on) return;
  const sel = $('#sTrConn'), list = (s.connection && s.connection.profiles) || [];
  sel.replaceChildren(new Option('Подобрать само', ''), ...list.map(p => new Option(p.name, p.id)), new Option('Отдельный ключ…', 'own'));
  sel.value = s.translator_connection || ''; if (sel.selectedIndex < 0) sel.value = '';
  $('#sTrUrl').value = s.translator_base_url || s.base_url || ''; $('#sTrKey').value = '';
  $('#sTrKey').placeholder = TS.hasKey ? 'Ключ сохранён (пустое поле не меняет его)' : 'sk-…';
  $('#sTrId').value = ''; $('#sTrId').hidden = true;
  $('#sTrQuality').value = s.translator_quality || 'high'; $('#sTrPrice').value = priceField(s.translator_price);
  $('#sTrParts').checked = !!s.translator_parts;
  renderPainters(s.translator_model || ''); queuePainters(0);
}
function renderPainters(current){
  const auto = !$('#sTrConn').value, own = $('#sTrConn').value === 'own', sel = $('#sTrModel'), items = auto ? [] : TS.items;
  $('#sTrOwn').hidden = !own;
  sel.replaceChildren(new Option(auto ? 'Подберётся вместе с ключом' : 'Лучшая из доступных', ''), ...items.map(m => new Option(m, m)));
  if (!auto){
    if (current && current !== HAND && !items.includes(current)) sel.append(new Option(current, current));
    sel.append(new Option('Вписать ID вручную…', HAND));
  }
  sel.value = auto ? '' : current; if (sel.selectedIndex < 0) sel.value = '';
  sel.disabled = auto; $('#sTrReload').disabled = auto;
  $('#sTrId').hidden = sel.value !== HAND;
  const st = $('#sTrStatus');
  st.textContent = auto ? 'Когда откроешь переводчик, я проверю сохранённые ключи и возьму тот, на котором есть модель для картинок.' : TS.status;
  st.classList.toggle('bad', !auto && TS.bad);
}
function queuePainters(delay = 450){
  clearTimeout(TS.timer);
  const token = ++TS.token, conn = $('#sTrConn').value, say = (text, bad) => { TS.status = text; TS.bad = !!bad; renderPainters($('#sTrModel').value); };
  if (!conn){ renderPainters(''); return; }
  if (conn === 'own' && (!$('#sTrUrl').value.trim() || (!$('#sTrKey').value.trim() && !TS.hasKey))){ TS.items = []; say('Впиши адрес и ключ, и я загружу список моделей.'); return; }
  say('Загружаю список моделей…');
  TS.timer = setTimeout(async () => {
    let r = null;
    try { r = await api().painter_models({translator_connection: conn, translator_base_url: $('#sTrUrl').value.trim(), translator_api_key: $('#sTrKey').value.trim()}); } catch (e) {}
    if (token !== TS.token) return;
    TS.items = (r && r.models) || [];
    if (!r || r.error) say((r && r.error) || 'Список не загрузился. Нажми «Обновить».', true);
    else if (!TS.items.length) say('На этом ключе нет моделей, которые рисуют. Выбери другой ключ.', true);
    else say('На этом ключе ' + plural(TS.items.length, 'модель умеет', 'модели умеют', 'моделей умеют') + ' рисовать. Первые в списке точнее меняют надписи.');
  }, delay);
}
$('#sTrConn').onchange = () => { TS.items = []; renderPainters(''); queuePainters(0); };
$('#sTrModel').onchange = () => { $('#sTrId').hidden = $('#sTrModel').value !== HAND; if (!$('#sTrId').hidden) $('#sTrId').focus(); };
$('#sTrReload').onclick = () => queuePainters(0);
['#sTrUrl', '#sTrKey'].forEach(k => $(k).addEventListener('input', () => queuePainters()));
function painterForm(){
  if (!TS.on) return {};
  const model = $('#sTrModel').value;
  return {translator_connection: $('#sTrConn').value, translator_base_url: $('#sTrUrl').value.trim(), translator_api_key: $('#sTrKey').value.trim(),
          translator_model: model === HAND ? $('#sTrId').value.trim() : model, translator_quality: $('#sTrQuality').value,
          translator_price: $('#sTrPrice').value.trim(), translator_parts: $('#sTrParts').checked};
}
