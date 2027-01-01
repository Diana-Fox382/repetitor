/* Словарик переводчика: какие слова как переводить, новеллы со своими героями и памятью, поправленные переводы. Хранит всё и
   передаёт модели программа (glossary.py, tutor.py), здесь панель, полоска «Новелла» и правка под готовым снимком. */
const D = {st: null, tab: 'all', old: '', naming: false, from: null};
const flat = x => String(x || '').split(' / ').join('\n');

/* ---------- открыть и закрыть ---------- */
async function openDict(tab){
  if (!api()) return;
  D.st = await api().glossary_state();
  D.tab = tab || (D.st.active ? 'novel' : 'all'); D.old = ''; D.naming = false;
  renderDict(); wordForm();
  $('#dict').classList.add('open');
}
function closeDict(){ if (!$('#dict').classList.contains('open')) return false; $('#dict').classList.remove('open'); return true; }
$('#tDict').onclick = () => openDict();
$('#dClose').onclick = closeDict;
$('#dict').addEventListener('click', e => { if (e.target.id === 'dict') closeDict(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && closeDict()) e.stopImmediatePropagation(); }, true);
app.glossaryChanged = async () => {  // модель записала новое слово, пока панель открыта
  if (!api() || !$('#dict').classList.contains('open')) return;
  D.st = await api().glossary_state(); renderDict();
};
const dictSay = r => { if (r && r.error){ toast(r.error, 4500); return false; } D.st = Object.assign({}, D.st, r); renderDict(); return true; };

/* ---------- панель ---------- */
const dictBook = () => D.tab === 'novel' ? D.st.novel : D.st.common;
function renderDict(){
  const s = D.st, novel = D.tab === 'novel', book = dictBook();
  document.querySelectorAll('#dict .ctab').forEach(t => { t.classList.toggle('on', t.dataset.dict === D.tab); t.setAttribute('aria-selected', String(t.dataset.dict === D.tab)); });
  $('#dPick').hidden = !novel;
  const sel = $('#dBook');
  sel.replaceChildren(new Option('Обычный перевод, без новеллы', ''), ...s.books.map(b => new Option(b.name, b.id)));
  sel.value = s.active || '';
  $('#dNaming').hidden = !D.naming;
  $('#dNew').hidden = D.naming;
  $('#dHint').textContent = !novel ? 'Эти слова действуют во всех переводах.'
    : book ? 'Эти слова действуют, пока включена новелла. Общие слова тоже работают.'
    : 'Новелла помнит своих героев: как их зовут, какого они рода, кто с кем на «ты» и что было раньше. Подойдёт для игры, книги, комикса и для своей истории.';
  $('#dNovel').hidden = !(novel && book);
  if (novel && book){
    if (document.activeElement !== $('#dName')) $('#dName').value = book.name;
    if (document.activeElement !== $('#dAbout')) $('#dAbout').value = book.about;
    $('#dLearn').checked = !!book.learn;
    $('#dTail').textContent = book.tail ? 'Помню последние реплики: ' + book.tail + '.' : 'Последние реплики запомню, когда начнём переводить.';
    $('#dForget').hidden = !book.tail;
  }
  $('#dWords').hidden = !book;
  $('#dDrop').hidden = !(novel && book);
  if (book) wordRows(book);
}
function wordRows(book){  // свои слова первыми, найденные моделью за ними
  const list = $('#dList'); list.innerHTML = '';
  if (!book.words.length){ list.append(el('p', 'sub', 'Пока пусто. Например: слово «Unity», перевод пустой, заметка «программа».')); return; }
  book.words.forEach(w => {
    const row = el('div', 'dw' + (w.by === 'found' ? ' found' : '') + (D.old === w.source ? ' on' : '')), text = el('button', 'dwt'), x = el('button', 'dwx', '✕');
    text.type = x.type = 'button'; text.title = 'Поправить'; x.title = 'Убрать из словарика'; x.setAttribute('aria-label', 'Убрать «' + w.source + '»');
    text.append(el('b', '', w.source), ' ', w.target ? el('span', '', '→ ' + w.target) : el('i', '', 'не переводить'));
    const about = [w.note, w.by === 'found' ? 'нашлось само' : ''].filter(Boolean).join(' · ');
    if (about) text.append(el('small', '', about));
    text.onclick = () => { D.old = w.source; wordForm(w); renderDict(); $('#dTo').focus(); };
    x.onclick = async () => { if (D.old === w.source) wordForm(); dictSay(await api().word_remove(book.id, w.source)); };
    row.append(text, x); list.append(row);
  });
}
function wordForm(w){  // одна форма и для нового слова, и для правки
  D.old = w ? w.source : '';
  $('#dFrom').value = w ? w.source : ''; $('#dTo').value = w ? w.target : ''; $('#dNote').value = w ? w.note : '';
  $('#dAdd').textContent = w ? 'Сохранить' : 'Добавить'; $('#dUndo').hidden = !w;
}
async function saveWord(){
  const book = dictBook(), from = $('#dFrom').value.trim();
  if (!book) return;
  if (!from){ $('#dFrom').focus(); toast('Впиши слово, как оно выглядит в оригинале', 3500); return; }
  const r = await api().word_put(book.id, from, $('#dTo').value.trim(), $('#dNote').value.trim(), D.old);
  if (r && !r.error) wordForm();
  if (dictSay(r)) $('#dFrom').focus();
}
$('#dAdd').onclick = saveWord;
$('#dUndo').onclick = () => { wordForm(); renderDict(); };
['#dFrom', '#dTo', '#dNote'].forEach(k => $(k).addEventListener('keydown', e => { if (e.key === 'Enter'){ e.preventDefault(); saveWord(); } }));
document.querySelectorAll('#dict .ctab').forEach(t => t.onclick = () => { D.tab = t.dataset.dict; wordForm(); renderDict(); });

/* ---------- новеллы ---------- */
$('#dBook').onchange = async () => { wordForm(); dictSay(await api().glossary_use($('#dBook').value)); };
$('#dNew').onclick = () => { D.naming = true; renderDict(); $('#dNewName').value = ''; $('#dNewName').focus(); };
async function makeNovel(){
  const name = $('#dNewName').value.trim();
  if (!name){ $('#dNewName').focus(); return; }
  D.naming = false;
  if (dictSay(await api().glossary_add(name))) $('#dAbout').focus();
}
$('#dMake').onclick = makeNovel;
$('#dNewName').addEventListener('keydown', e => { if (e.key === 'Enter'){ e.preventDefault(); makeNovel(); } });
const novelEdit = async data => { if (D.st.novel) dictSay(await api().glossary_edit(D.st.novel.id, data)); };
$('#dName').onchange = () => novelEdit({name: $('#dName').value});
$('#dAbout').onchange = () => novelEdit({about: $('#dAbout').value});
$('#dLearn').onchange = () => novelEdit({learn: $('#dLearn').checked});
$('#dForget').onclick = async () => dictSay(await api().glossary_forget(D.st.novel.id));
$('#dDrop').onclick = async () => {
  const b = $('#dDrop');
  if (b.dataset.armed !== '1'){ b.dataset.armed = '1'; b.textContent = 'Точно удалить вместе со словами?'; setTimeout(() => { b.dataset.armed = ''; b.textContent = 'Удалить новеллу'; }, 4000); return; }
  b.dataset.armed = ''; b.textContent = 'Удалить новеллу'; wordForm();
  dictSay(await api().glossary_drop(D.st.novel.id));
};
function bookBar(){  // полоска над кнопками: какая новелла сейчас включена
  const b = (T.who || {}).book || {}, box = $('#trBook');
  box.hidden = !(b.id && S.space === 'translate');
  $('#trBookName').textContent = b.name || '';
}
$('#trBookName').onclick = () => openDict('novel');
$('#trBookOut').onclick = async () => { await api().glossary_use(''); toast('Обычный перевод. Новелла никуда не делась, она в словарике.', 3500); };

/* ---------- что записалось вместе с ответом ---------- */
function wordsNote(m, words){
  const body = m && m.querySelector('.body'); if (!body) return;
  const old = body.querySelector(':scope > .trwords'); if (old) old.remove();
  if (!words || !words.length) return;
  const box = el('div', 'trwords'), found = words.every(w => w.by === 'found');
  box.append(el('span', '', found ? 'Новые имена:' : 'В словарике:'));
  words.forEach(w => {
    const chip = el('span', 'trw'), name = el('button', '', w.source + (w.target ? ' → ' + w.target : ', не переводить')), x = el('button', 'trwx', '✕');
    name.type = x.type = 'button'; name.title = w.note || 'Открыть словарик'; x.title = 'Убрать из словарика';
    name.onclick = async () => { await openDict(w.book === 'common' ? 'all' : 'novel'); const it = (dictBook() || {words: []}).words.find(q => q.source === w.source); if (it){ wordForm(it); renderDict(); $('#dTo').focus(); } };
    x.onclick = async () => { await api().word_remove(w.book, w.source); chip.remove(); if (!box.querySelector('.trw')) box.remove(); };
    chip.append(name, x); box.append(chip);
  });
  const cost = body.querySelector(':scope > .cost');
  if (cost) cost.before(box); else body.append(box);
}

/* ---------- поправить перевод одной надписи ---------- */
function editPair(card, p, i, row){
  if (row.querySelector('.tredit')) return;
  const b = row.querySelector('b'), box = el('div', 'tredit'), ta = el('textarea'), ok = el('button', 'btn primary', 'Сохранить'), no = el('button', 'btn', 'Отмена');
  ta.rows = 1; ta.value = flat(p.pairs[i][1]); ok.type = no.type = 'button';
  const fit = () => { ta.style.height = 'auto'; ta.style.height = ta.scrollHeight + 2 + 'px'; };
  const close = () => { box.remove(); b.hidden = false; };
  const save = async () => {
    if (S.busy){ toast('Подожди, пока я договорю'); return; }
    ok.disabled = true; ok.textContent = 'Рисую…';
    const r = await api().pair_edit(p.id, i, ta.value);
    if (!r || r.error){ ok.disabled = false; ok.textContent = 'Сохранить'; toast((r && r.error) || 'Не получилось поправить', 5000); return; }
    const fresh = pictureCard(r.picture); card.replaceWith(fresh); showPairs(fresh, r.picture.pairs);
    remember(fresh, i, r.suggest);
  };
  ok.onclick = save; no.onclick = close; ta.addEventListener('input', fit);
  ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey){ e.preventDefault(); save(); } if (e.key === 'Escape'){ e.stopPropagation(); close(); } });
  const row2 = el('div', 'trsetdo'); row2.append(ok, no);
  b.hidden = true; box.append(ta, row2); b.after(box); fit(); ta.focus(); ta.select();
}
async function remember(card, i, s){  // поправленное слово пригодится и дальше
  const row = card.querySelectorAll('.trpairs p')[i], book = ((T.who || {}).book || {}).id || 'common';
  if (!row || !s) return;
  const box = el('div', 'trkeep');
  const done = async (source, target) => {
    const r = await api().word_put(book, source, target);
    if (!r || r.error){ toast((r && r.error) || 'Не получилось записать', 4000); return; }
    const undo = el('button', 'qlink', 'Убрать'); undo.type = 'button';
    undo.onclick = async () => { await api().word_remove(book, r.word.source); box.remove(); };
    box.replaceChildren(el('span', '', 'В словарике: ' + r.word.source + ' → ' + (r.word.target || 'не переводить') + '. Дальше буду переводить так.'), undo);
  };
  row.append(box);
  if (s.source){ await done(s.source, s.target); return; }
  const to = el('input'), from = el('input'), words = el('div', 'trkeepw'), no = el('button', 'qlink', 'Не надо');
  to.value = s.target; from.placeholder = 'слово в оригинале'; no.type = 'button'; no.onclick = () => box.remove();
  const go = () => { if (from.value.trim()) done(from.value.trim(), to.value.trim()); else from.focus(); };
  [to, from].forEach(x => x.addEventListener('keydown', e => { if (e.key === 'Enter'){ e.preventDefault(); go(); } }));
  s.options.forEach(w => { const c = el('button', 'onscreen', w); c.type = 'button'; c.onclick = () => done(w, to.value.trim()); words.append(c); });
  box.append(el('span', '', 'Запомнить это слово? Какое оно в оригинале:'), to, words);
  if (!s.options.length) box.append(from);
  box.append(no);
  row.scrollIntoView({block: 'nearest', behavior: 'smooth'});
}
