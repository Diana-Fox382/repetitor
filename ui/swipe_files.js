/* Свайпалка для файлов: стартовое окно с быстрыми папками и карточка файла.
   Свайпы, отмена, порядок и итог общие с фото, они в index.html (объект SW). Что в файле и почему он, скорее
   всего, не нужен, решает программа (swipe_files.py), здесь это только рисуется. */
const SWF = (() => {
SW_ORDERS.file = [['junk', 'Сначала мусор'], ['kinds', 'По видам'], ['size', 'Сначала большие'], ['small', 'Сначала маленькие'],
                  ['old', 'Сначала старые'], ['new', 'Сначала новые'], ['name', 'По имени'], ['site', 'По сайту, откуда скачано']];
const start = $('#swfStart'), files = n => plural(n, 'файл', 'файла', 'файлов'), folders = n => plural(n, 'папка', 'папки', 'папок');
const my = {emoji: {}, wait: {junk: 'Ищу мусор: копии, лишние установщики, распакованные архивы', size: 'Считаю, сколько занимают папки',
                              small: 'Считаю, сколько занимают папки', site: 'Смотрю, откуда скачаны файлы'}};

/* ---------- стартовое окно ---------- */
$('#swfOrder').replaceChildren(...SW_ORDERS.file.map(([v, t]) => new Option(t, v)));
my.start = () => {
  $('#swfDirs').value = S.info.swipe_files_dirs || 'whole'; $('#swfOrder').value = S.info.swipe_files_order || 'junk';
  $('#swfPlaces').replaceChildren(el('p', 'sub', 'Смотрю, что в папках…'));
  start.classList.add('open'); places();
};
async function places(){  // «Загрузки», «Рабочий стол», «Документы»: сколько там всего и сколько нового
  const r = await api().swipe_places($('#swfDirs').value);
  if (r.error){ start.classList.remove('open'); toast(r.error, 5000); return; }
  S.info.swipe_files_dirs = $('#swfDirs').value;
  $('#swfPlaces').replaceChildren(...(r.places || []).map((p, i) => {
    const b = el('button', 'btn swplace' + (i ? '' : ' primary')), t = el('span'), all = p.files + p.folders;
    b.type = 'button'; b.dataset.place = p.key; b.title = p.path; b.disabled = !all;
    const what = [p.files && files(p.files), p.folders && folders(p.folders)].filter(Boolean).join(' и ');
    t.append(el('b', '', p.name), el('small', '', !all ? 'пусто' : p.seen ? (p.fresh ? 'ещё не решено: ' + p.fresh + ' из ' + all : 'нового нет')
      : what + (p.size ? ', ' + bytesText(p.size) : '')));
    b.append(el('i', '', p.icon), t);
    b.onclick = () => open(p.path);
    return b;
  }));
}
async function open(folder){
  const r = await api().swipe_open(folder, $('#swfDirs').value, $('#swfOrder').value, 'file');
  if (r.error){ toast(r.error, 6000); return; }
  if (!r.items.length){ toast('В этой папке нет файлов, которые можно разобрать', 5000); return; }
  start.classList.remove('open'); swMode('file');
  my.emoji = r.emoji || {}; S.info.swipe_files_dirs = r.subfolders; S.info.swipe_files_order = r.order;
  Object.assign(SW, {items: r.items, pos: r.pos, hist: [], views: {}, folder: r.folder, pending: null, tab: 'del'});
  $('#swSound').hidden = !r.items.some(x => x.kind === 'video');
  $('#swFound').classList.remove('show'); $('#swAnal').textContent = '';
  $('#swipe').classList.add('open'); closeClean(); closeCleanMenu();
  const left = r.items.filter(x => !x.mark).length;
  if (r.resumed) toast(left ? 'Ещё не решено: ' + left : 'Нового ничего нет, по остальным всё решено', 3500);
  swOrdered(r);
}
$('#swfDirs').onchange = places;
$('#swfClose').onclick = () => start.classList.remove('open');
$('#swfPick').onclick = async () => {
  const r = await api().swipe_pick();
  if (r.error){ toast(r.error, 5000); return; }
  if (r.folder) await open(r.folder);
};

/* ---------- карточка ---------- */
my.found = f => [[f.copy, 'копия', 'копии', 'копий'], [f.setup, 'лишний установщик', 'лишних установщика', 'лишних установщиков'],
  [f.unpacked, 'распакованный архив', 'распакованных архива', 'распакованных архивов'], [f.part, 'недокачанный', 'недокачанных', 'недокачанных'],
  [f.empty, 'пустой', 'пустых', 'пустых'], [f.dead, 'ярлык в никуда', 'ярлыка в никуда', 'ярлыков в никуда']]
  .filter(x => x[0]).map(x => plural(...x)).join(', ');

my.card = (v, it, box) => {  // false: показывать нечего, карточка уже другая
  if (v.gone){  // файл успели убрать мимо Свайпалки: из Проводника или советчиком
    it.mark = 'keep'; api().swipe_mark(it.id, 'keep').catch(() => {});
    toast('«' + it.name + '» уже нет на диске', 2500);
    SW.pos = swNextIndex(SW.pos + 1);
    if (SW.pos >= SW.items.length) swEnd(); else swShow();
    return false;
  }
  if (v.size !== undefined && v.size !== it.size){ it.size = v.size; swRenderCount(); }  // размер папки узнаётся только сейчас
  $('#swCard').dataset.ext = it.name.split('.').pop().toLowerCase();
  about(v, it); swRenderTags(it, warnings(v, it));
  if (v.kind !== 'image' && v.kind !== 'video'){ const f = face(v); box.replaceWith(f); if (v.kind === 'list') fit(f, v.more); }
  return true;
};
function fit(box, more){  // список не влез: убрать лишние строки целиком и честно написать, сколько ещё
  const rows = [...box.querySelectorAll('.swfrow')];
  while (box.scrollHeight > box.clientHeight + 1 && rows.length > 2){
    rows.pop().remove(); more++;
    (box.querySelector('.swfmore') || box.appendChild(el('div', 'swfmore'))).textContent = 'и ещё ' + more;
  }
}
function warnings(v, it){
  const out = (v.tags || []).slice(), s = SW.series[it.id];
  if (s){  // последняя из копий: если удалить и её, файла не останется совсем
    const rest = SW.items.filter(x => x !== it && SW.series[x.id] && SW.series[x.id].g === s.g);
    if (rest.length && rest.every(x => x.mark === 'del')) out.push(['blur', 'Остальные копии уже в «удалить»']);
  }
  const pair = SW.items.find(x => x.id === SW.pairs[it.id]);  // архив и папка, в которую он распакован
  if (pair && pair.mark === 'del') out.push(['blur', it.kind === 'folder' ? 'Архив с этим уже в «удалить»' : 'Распакованная папка уже в «удалить»']);
  return out;
}
function about(v, it){  // под карточкой: имя, что это, откуда, сколько лежит, и три кнопки
  const line = el('div', 'swfname');
  line.append(el('b', '', it.rel), ' · ' + bytesText(it.size) + (v.files === undefined ? '' : ', ' + files(v.files)));
  const acts = el('div', 'swfacts'), act = (text, title, f) => { const b = el('button', 'qlink', text); b.type = 'button'; b.title = title; b.onclick = f; acts.append(b); };
  const call = async name => { const r = await api()[name](it.id); if (r && r.error) toast(r.error, 4500); };
  if (v.open) act('Открыть', 'Как двойной щелчок в Проводнике', () => call('swipe_launch'));
  act('Показать в папке', 'Открыть Проводник на этом файле', () => call('swipe_reveal'));
  act('Что это за файл?', 'Спросить советчика: ему уйдёт досье, без содержимого', () => { $('#adv').classList.add('over'); app.advOpen([v.path]); });
  $('#swName').replaceChildren(line, el('div', 'swfabout', v.about.join(' · ')), ...(v.note ? [el('div', 'swfnote', v.note)] : []), acts);
}
my.back = () => {  // закрыли советчика: вдруг он как раз убрал этот файл
  $('#adv').classList.remove('over');
  const it = SW.items[SW.pos];
  if (it && $('#swipe').classList.contains('open') && $('#swEnd').hidden){ delete SW.views[it.id]; swShow(); }
};
function face(v){
  if (v.kind === 'text') return el('pre', 'swpaper' + (v.lines.length > 14 ? ' long' : ''), v.lines.join('\n'));
  if (v.kind === 'table'){
    const box = el('div', 'swpaper sheet'), t = el('table');
    v.rows.forEach(r => { const tr = el('tr'); r.forEach(c => tr.append(el('td', /^-?[\d\s.,]+$/.test(c) ? 'num' : '', c))); t.append(tr); });
    box.append(t); return box;
  }
  if (v.kind === 'list'){
    const box = el('div', 'swflist');
    if (v.root) box.append(el('div', 'swfroot', '📁 ' + v.root));
    v.list.forEach(r => { const row = el('div', 'swfrow');
      row.append(el('i', '', r.dir ? '📁' : '📄'), el('span', '', r.name), el('small', '', r.dir ? (r.files ? files(r.files) : '') : bytesText(r.size)));
      box.append(row); });
    if (v.more) box.append(el('div', 'swfmore', 'и ещё ' + v.more));
    if (!v.list.length) box.append(el('div', 'swfmore', 'Здесь пусто'));
    return box;
  }
  const box = el('div', 'swicon');
  if (v.icon){ const im = new Image(); im.src = v.icon; im.alt = ''; im.className = 'swfico'; im.draggable = false; box.append(im); } else box.append(el('i', '', v.emoji));
  box.append(el('b', '', v.title));
  (v.lines || []).filter(Boolean).forEach(t => box.append(el('div', 'swfline', t)));
  if (v.kind === 'audio'){ const a = document.createElement('audio'); a.controls = true; a.src = v.url; box.append(a); }
  return box;
}
return my;
})();
