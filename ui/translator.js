/* Переводчик: свой разговор о языках, снимки с переводом и перевод прямо на экране. Переводит и рисует программа
   (translator.py, screentext.py, ocr.py), здесь кнопки, лента с картинками, сравнение с оригиналом и раздел в настройках.
   Ввод, снимки, правка и история общие с обычным чатом (index.html). */
const T = {who: {state: '', model: '', reply: 'fast', lang: 'ru', langs: [], words: {}, screen: {}}, t0: 0, timer: 0, redo: null, later: false};
const trKey = () => (T.who.screen || {}).hotkey || 'Shift+F9', trAgainKey = () => (T.who.screen || {}).again || 'F8';
Object.assign(ACT_ICONS, {
  pcopy: ACT_ICONS.copy,
  psave: '<svg class="i" viewBox="0 0 24 24"><path d="M12 4.5v10M7.8 10.6L12 14.8l4.2-4.2"/><path d="M5 18.8h14"/></svg>',
  popen: '<svg class="i" viewBox="0 0 24 24"><path d="M13.5 5H19v5.5M18.6 5.4L11.5 12.5"/><path d="M18 14v3.5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h3.5"/></svg>',
});
Object.assign(ACT_TITLES, {pcopy: 'Скопировать картинку', psave: 'Сохранить картинку в файл', popen: 'Открыть крупно, в просмотрщике Windows'});
const PIC_ACTS = ['pcopy', 'psave', 'popen', 'regen', 'del'];

/* ---------- войти и выйти ---------- */
const shortModel = id => String(id || '').split('/').pop();
app.painter = who => {  // чем переводить и рисовать, на какой язык, готов ли перевод с экрана: приходит при запуске и когда что-то меняется
  Object.assign(T.who, who || {});
  $('#bTr').hidden = false;
  const s = T.who, meta = $('#tMeta'), words = s.words || {}, paint = s.reply === 'picture';
  meta.textContent = !paint ? (words.model ? 'переводит ' + shortModel(words.model) : '') : s.state === 'ready' ? 'рисует ' + shortModel(s.model)
    : s.state === 'search' ? 'ищу, чем рисовать…' : s.state === 'none' ? 'нужен ключ для картинок' : '';
  meta.classList.toggle('bad', paint && s.state === 'none');
  document.querySelectorAll('#trMode button').forEach(b => b.setAttribute('aria-checked', String(b.dataset.reply === s.reply)));
  const sel = $('#trLang');
  if (sel.options.length !== (s.langs || []).length) sel.replaceChildren(...s.langs.map(([k, name]) => new Option(name, k)));
  sel.value = s.lang || 'ru';
  const can = !!(s.screen && s.screen.can);
  $('#trRegion').hidden = $('#trWhole').hidden = !can;
  const more = $('#trAgain');  // место уже выбирали: его можно переводить одной клавишей
  more.hidden = !(can && s.screen.ready && s.screen.place);
  more.title = 'То же место, что в прошлый раз, без выделения. ' + (s.screen && !s.screen.again_error ? trAgainKey() + ' делает это в любой программе, даже когда Репетитор свёрнут: одно нажатие переводит, следующее убирает перевод' : 'Второе нажатие убирает перевод');
  $('#trAgain .kbd').textContent = trAgainKey(); $('#trAgain .kbd').hidden = !!(s.screen && s.screen.again_error);
  trSetup(); bookBar();
  if (S.space !== 'translate') return;
  trPlaceholder();
  const e = $('#empty'), look = JSON.stringify([s.state === 'none' && paint, words.best, can, trKey(), trAgainKey()]);
  if (e && e.dataset.look !== undefined && e.dataset.look !== look){ e.replaceWith(trEmpty()); applyHint(); }
};
const trPlaceholder = () => { input.placeholder = 'Текст, вопрос или снимок…'; };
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

$('#trLang').onchange = async () => { if (api()) app.painter(await api().translator_lang($('#trLang').value)); input.focus(); };

function trNote(text, buttons){  // заметка на чистом листе: чего не хватает или что советую
  const need = el('div', 'trneed'), row = el('div');
  need.append(el('p', '', text), row);
  buttons.forEach(([label, main, fn]) => { const b = el('button', 'btn' + (main ? ' primary' : ''), label); b.type = 'button'; b.onclick = fn; row.append(b); });
  return need;
}
function trEmpty(){  // чистый лист: что тут можно, что советую и чего не хватает
  const d = el('div', 'empty'), s = T.who, words = s.words || {}, can = !!(s.screen && s.screen.can), none = s.state === 'none' && s.reply === 'picture';
  d.id = 'empty'; d.dataset.look = JSON.stringify([none, words.best, can, trKey(), trAgainKey()]);
  d.innerHTML = '<h2>Переведу на любой язык</h2>'
    + '<p><b>Словами.</b> Напиши или вставь текст и скажи, на какой язык. Можно спросить о слове, проверить письмо, потренироваться в разговоре или дать шутку, которую трудно перевести.</p>'
    + (can ? '<p><b>Прямо на экране.</b> Нажми <span class="nowrap"><span class="kbd" data-shotkey></span></span> в любой программе и выдели место мышкой: перевод ляжет поверх него. <span class="nowrap"><span class="kbd">Enter</span>:</span> весь экран, <span class="nowrap"><span class="kbd">Esc</span>:</span> убрать.</p>'
      + '<p><b>То же место ещё раз.</b> Выделяешь один раз, а дальше <span class="kbd" data-akey></span> в любой программе сразу переводит это место, и следующее нажатие убирает перевод. Репетитор при этом может быть свёрнут: удобно для видео, уроков и программ на другом языке.</p>' : '')
    + '<p><b>Снимок или картинка.</b> Нажми <span class="kbd" data-hotkey>F9</span> или вставь через <span class="nowrap"><span class="kbd">Ctrl</span>+<span class="kbd">V</span>,</span> потом <span class="nowrap"><span class="kbd">Enter</span>.</span></p>'
    + '<p><b>Новелла, игра или своя история.</b> В <button class="qlink" type="button" data-dictlink>словарике</button> можно записать имена и слова, которые нельзя переводить, и включить новеллу: она помнит героев и то, что было раньше.</p>';
  const head = d.querySelector('h2');
  if (none) head.after(trNote('Чтобы заново нарисовать картинку с переводом, нужна модель, которая рисует, например GPT Image. На твоих ключах такой не нашлось. Добавь ключ для картинок или выбери «Быстро»: там рисовать ничего не нужно.',
    [['Добавить ключ', true, $('#tSet').onclick], ['Быстро', false, () => $('#trMode [data-reply=fast]').click()]]));
  if (words.best) head.after(trNote('На твоём ключе «' + words.best.name + '» есть ' + shortModel(words.best.model) + '. В сравнениях переводчиков этой осени и зимы она среди лучших: точнее передаёт смысл, тон и игру слов. Сейчас переводит '
    + (shortModel(words.model) || 'модель из обычного чата') + '. Обычный чат не изменится.',
    [['Переводить ею', true, async () => app.painter(await api().translator_words(words.best.connection, words.best.model))],
     ['Оставить как есть', false, async () => app.painter(await api().words_later())]]));
  d.querySelectorAll('[data-shotkey]').forEach(e => { e.textContent = trKey(); });
  d.querySelectorAll('[data-akey]').forEach(e => { e.textContent = trAgainKey(); });
  d.querySelector('[data-dictlink]').onclick = () => openDict('novel');
  return d;
}

/* ---------- перевод прямо на экране ---------- */
function trSetup(force){  // модуль, который читает текст: спросить, показать, как качается, или что не вышло
  const s = T.who.screen || {}, st = s.setup, box = $('#trSetup'), on = S.space === 'translate' && !s.ready && (!!st || force || (T.who.reply === 'fast' && !T.later));
  box.classList.toggle('show', !!on);
  if (!on) return;
  const load = st && st.state === 'load', bad = st && st.state === 'error', row = $('#trSetupDo'), bar = $('#trSetupBar');
  $('#trSetupText').textContent = load ? st.text + (st.total > 1 ? ' ' + Math.round(100 * st.done / st.total) + '%' : '') : bad ? st.text
    : 'Чтобы читать текст со снимков и экрана, нужно один раз скачать модуль, около ' + (s.size || 70) + ' МБ. Читает он прямо на твоём компьютере.';
  bar.hidden = !load; if (load) bar.firstChild.style.width = Math.max(3, 100 * st.done / Math.max(1, st.total)) + '%';
  const mode = load ? 'load' : bad ? 'bad' : 'ask';
  if (row.dataset.mode === mode && row.dataset.link === String(bad ? st.link || '' : '')) return;  // кнопку под мышкой не пересоздаём
  row.dataset.mode = mode; row.dataset.link = bad ? st.link || '' : ''; row.innerHTML = '';
  const add = (text, main, fn) => { const b = el('button', main ? 'btn primary' : '', text); b.type = 'button'; b.onclick = fn; row.append(b); };
  const start = async () => app.painter(await api().screen_setup());
  if (load) add('Остановить', false, async () => app.painter(await api().screen_setup_stop()));
  else {
    if (bad && st.link) add('Открыть сайт Microsoft', false, () => api().open_link(st.link));
    add(bad ? 'Попробовать ещё раз' : 'Скачать', true, start);
    add('Не сейчас', false, async () => { T.later = true; if (bad) app.painter(await api().screen_setup_stop()); else trSetup(); });
  }
}
app.screenSetup = st => { T.who.screen = Object.assign({}, T.who.screen, {setup: st}); trSetup(); };
async function trScreen(what){
  if (!api()) return;
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  const r = await api().screen_translate(what);
  if (!r || !r.error) return;
  if (r.fix === 'reader'){ T.later = false; trSetup(true); } else toast(r.error, 5000);
}
$('#trRegion').onclick = () => trScreen('region');
$('#trWhole').onclick = () => trScreen('screen');
$('#trAgain').onclick = () => trScreen('again');
app.screenDone = chat => {  // место перевела клавиша, лента об этом ещё не знает
  if (S.space !== 'translate' || S.busy || S.editing) return;
  const last = nearBottom(), at = log.scrollTop;
  renderChat(chat);
  if (!last) log.scrollTop = at;  // читала то, что выше: оставляем её там же
};
app.screenShot = async a => {  // место на экране выбрано: спрашиваем за неё, а недописанное остаётся в поле
  if (S.space !== 'translate') return;
  if (S.busy){ toast('Подожди, пока я договорю'); return; }
  const text = input.value, own = S.atts; input.value = ''; S.atts = [a];
  await send('Переведи на экране');
  input.value = text; S.atts = own; renderAtts(); autosize(); updateSend();
};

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
  box._pic = p;
  if (p.screen) add('Показать на экране', 'Перевод ляжет поверх того же окна, а нажимать можно настоящие кнопки под ним', async () => {
    const r = await api().picture_show(p.id);
    if (r && r.error) toast(r.error, 6000); else if (r && r.ok) app.marksShown('tr:' + p.id, r.seconds);
  });
  if (p.finer > 1) add('Чётче, по частям', 'Страница большая, и мелкий текст мог поплыть. Разрежу её на части (' + p.finer + '), переведу каждую крупно и соберу обратно', () => sharpen(box.closest('.msg')));
  if (p.pairs && p.pairs.length) add('Текстом', 'Показать перевод словами: его можно скопировать и поправить', () => showPairs(box, p.pairs));
  else if (p.from && !p.pairs) add('Текстом', 'Написать этот перевод словами: его можно скопировать', () => inWords([p.from]));
  return box;
}
function showPairs(box, pairs){  // что было на снимке и как перевелось
  const old = box.querySelector('.trpairs');
  if (old){ old.remove(); return; }
  const list = el('div', 'trpairs'), lines = flat;
  pairs.forEach(([a, b], i) => {
    const p = el('p'), fix = el('button', 'trfix'); fix.type = 'button'; fix.title = 'Поправить перевод'; fix.setAttribute('aria-label', 'Поправить перевод'); fix.innerHTML = ACT_ICONS.edit;
    fix.onclick = () => editPair(box, box._pic, i, p);
    p.append(el('span', '', lines(a)), el('b', '', lines(b)), fix); list.append(p);
  });
  const copy = el('button', 'onscreen', 'Скопировать перевод'); copy.type = 'button';
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(pairs.map(p => lines(p[1])).join('\n')); toast('Перевод скопирован', 2000); } catch (e) { toast('Не получилось скопировать. Выдели текст мышкой.', 4000); }
  };
  list.append(copy); box.append(list);
  list.scrollIntoView({block: 'nearest', behavior: 'smooth'});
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
app.onDrawn = (turn, pictures, note, usage, words) => {
  if (!S.cur) return;
  const m = S.cur.closest('.msg'); m.dataset.turn = turn;
  showPictures(m, {pictures, note, usage});
  wordsNote(m, words);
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
  if (fix === 'reader'){ T.later = false; trSetup(true); return; }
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
const HAND = '?';  // «вписать ID вручную»
const TW = {found: null, own: '', status: ''};
const wordsValue = (conn, model) => model ? conn + '|' + model : '';
function renderWords(s){
  const sel = $('#sTrWords'), profiles = (s.connection && s.connection.profiles) || [], now = $('#sTrWords').value;
  const same = new Option('Та же, что в обычном чате' + (s.model ? ' (' + shortModel(s.model) + ')' : ''), '');
  const groups = [];
  if (TW.found && TW.found.length){
    const g = el('optgroup'); g.label = 'Лучше переводят, первые сверху';
    TW.found.forEach(x => g.append(new Option(shortModel(x.model) + (x.dear ? ' · дорогая' : '') + (profiles.length > 1 ? ' · ' + x.name : ''), wordsValue(x.connection, x.model))));
    groups.push(g);
  }
  profiles.forEach(p => {
    const models = (p.models || []).map(m => m.model || m.id).filter(Boolean);
    if (!models.length) return;
    const g = el('optgroup'); g.label = 'Сохранённые: ' + p.name;
    models.forEach(m => g.append(new Option(m, wordsValue(p.id, m)))); groups.push(g);
  });
  sel.replaceChildren(same, ...groups, new Option('Вписать ID вручную…', HAND));
  const want = TW.own !== null ? TW.own : now;
  if (want && want !== HAND && ![...sel.options].some(o => o.value === want)) sel.insertBefore(new Option(want.slice(want.indexOf('|') + 1), want), sel.children[1]);
  sel.value = want; if (sel.selectedIndex < 0) sel.value = '';
  $('#sTrWordsId').hidden = sel.value !== HAND;
  $('#sTrWordsStatus').textContent = TW.status || 'Она переводит в чате, снимки «Быстро» и экран. «Подобрать» посмотрит, какие модели есть на твоих ключах, и поставит сверху те, что лучше переводят. Это бесплатно.';
}
$('#sTrWords').onchange = () => { TW.own = $('#sTrWords').value; $('#sTrWordsId').hidden = TW.own !== HAND; if (TW.own === HAND) $('#sTrWordsId').focus(); };
$('#sTrFind').onclick = async () => {
  if (!api()) return;
  const b = $('#sTrFind'); b.disabled = true; $('#sTrWordsStatus').textContent = 'Смотрю списки моделей на сохранённых ключах…';
  try {
    const r = await api().words_models();
    TW.found = r.items || []; TW.status = r.error || (TW.found.length ? 'Нашлось: ' + plural(TW.found.length, 'модель', 'модели', 'моделей') + '. Первая без пометки «дорогая» хорошо подходит на каждый день.' : 'Знакомых сильных моделей на этих ключах не нашлось.');
    renderWords(TS.info);
    if (TW.found.length) $('#sTrWords').focus();
  } finally { b.disabled = false; }
};
function wordsForm(){
  let v = $('#sTrWords').value;
  if (v === HAND){ const id = $('#sTrWordsId').value.trim(); v = id ? '|' + id : ''; }
  const i = v.indexOf('|');
  return {translator_words_connection: v ? v.slice(0, i) : '', translator_words_model: v ? v.slice(i + 1) : '', screen_hotkey: $('#sTrHot').value.trim() || 'Shift+F9',
    screen_again_hotkey: $('#sTrAgain').value.trim() || 'F8'};
}
const AGAIN_NOTE = $('#sTrAgainNote').textContent;
const TS = {on: false, token: 0, timer: 0, items: [], status: '', bad: false, hasKey: false};
function fillPainter(s){
  TS.on = 'translator_connection' in s; TS.hasKey = !!s.translator_has_key; TS.items = [];
  if (!TS.on) return;
  TS.info = s; TW.own = wordsValue(s.translator_words_connection || '', s.translator_words_model || ''); TW.status = ''; $('#sTrWordsId').value = '';
  renderWords(s); $('#sTrHot').value = s.screen_hotkey || 'Shift+F9';
  const err = (T.who.screen || {}).hotkey_error;
  $('#sTrHotNote').textContent = err || 'Нажми её в любой программе и выдели место мышкой: перевод ляжет поверх него. Пробел: то же место, что в прошлый раз, Enter: весь экран, Esc: убрать.';
  $('#sTrHotNote').classList.toggle('bad', !!err);
  $('#sTrAgain').value = s.screen_again_hotkey || 'F8';
  const err2 = (T.who.screen || {}).again_error;
  $('#sTrAgainNote').textContent = err2 || AGAIN_NOTE; $('#sTrAgainNote').classList.toggle('bad', !!err2);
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
  return {...wordsForm(), translator_connection: $('#sTrConn').value, translator_base_url: $('#sTrUrl').value.trim(), translator_api_key: $('#sTrKey').value.trim(),
          translator_model: model === HAND ? $('#sTrId').value.trim() : model, translator_quality: $('#sTrQuality').value,
          translator_price: $('#sTrPrice').value.trim(), translator_parts: $('#sTrParts').checked};
}
