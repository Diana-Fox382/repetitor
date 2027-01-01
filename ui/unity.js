/* «Сделать в Unity»: карточка под ответом (кнопка, ход работы, «Остановить», «Вернуть как было») и связь с Unity в настройках.
   Работает всё это в программе (unityhands.py), здесь только вид. Карточку могли нарисовать заново, пока помощник работает:
   тогда она спрашивает у программы, что уже сделано. */
(() => {
const all = key => [...document.querySelectorAll('.aiunity[data-unity="' + key + '"]')];
const part = (card, sel) => card.querySelector(sel);
const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };

function tell(card, text, how){ const r = part(card, '.aires'); r.className = 'aires' + (how ? ' ' + how : ''); r.textContent = text || ''; }
function clear(card){ card.querySelectorAll('.unbtn,.unpic,.unnote').forEach(x => x.remove()); }
function add(card, text, fn, main){
  const b = make('button', (main ? 'airun' : 'aifix') + ' unbtn', text); b.type = 'button'; b.onclick = fn;
  part(card, '.aibtns').appendChild(b); return b;
}
function idle(card, text){ const b = part(card, '.airun'); b.hidden = false; b.disabled = false; b.textContent = text || 'Сделать в Unity'; }
function busy(card, text){ const b = part(card, '.airun'); b.hidden = false; b.disabled = true; b.textContent = text; }
function follow(card){  // лента едет за работой, только если она и так была внизу
  const box = $('#log');
  if (box.scrollHeight - box.scrollTop - box.clientHeight < 160) card.scrollIntoView({block: 'end'});
}

function say(card, text){
  const li = make('li'); li.append(make('span', 'unsay', text)); part(card, '.ailog').appendChild(li); return li;
}
function step(card, i, s){
  const li = part(card, '.ailog').lastElementChild || say(card, '');
  let row = li.querySelector('[data-i="' + i + '"]');
  if (!row){ row = make('div', 'unstep'); row.dataset.i = i; row.append(make('i')); li.appendChild(row); }
  const open = !!row.querySelector('details[open]');
  row.className = 'unstep ' + s.state;
  while (row.children.length > 1) row.lastElementChild.remove();
  if (!s.code){ row.append(make('span', '', s.text)); return; }
  const d = make('details'), pre = make('pre'); d.open = open;
  d.append(make('summary', '', s.text), pre); pre.append(make('code', '', s.code)); row.append(d);
}

function begin(card){
  clear(card); card.classList.add('began'); tell(card, '');
  busy(card, 'Работаю…');
  const b = add(card, 'Остановить', () => { b.disabled = true; b.textContent = 'Останавливаю…'; api().stop_unity(); });
}
function finish(card, ok, summary, end){
  end = end || {}; clear(card); card.classList.add('began');
  card.querySelectorAll('.unstep.go').forEach(r => r.className = 'unstep ' + (ok ? 'ok' : 'bad'));  // на чём остановились
  idle(card, ok || !end.back ? 'Сделать ещё раз' : 'Продолжить');
  tell(card, (ok ? '✓ ' : '■ ') + summary, ok ? 'ok' : 'bad');
  const notes = [];
  if (end.save) notes.push('Сцена не сохранена. Если всё нравится, нажми в Unity Ctrl+S.');
  if (end.files && end.files.length) notes.push((end.files.length > 1 ? 'Файлы: ' : 'Файл: ') + end.files.slice(0, 6).map(f => f.replace(/^Assets\//, '')).join(', ') + (end.files.length > 6 ? ' и ещё ' + (end.files.length - 6) : '') + '.');
  if (end.cost) notes.push('Потрачено ' + end.cost + '.');
  if (notes.length) card.appendChild(make('div', 'aihelp unnote', notes.join(' ')));
  if (end.pic){
    const p = make('img', 'unpic'); p.src = end.pic; p.alt = 'Игра в Unity после проверки'; p.onclick = e => { e.stopPropagation(); openImg(end.pic); };
    p.onerror = () => p.remove(); card.insertBefore(p, part(card, '.aires'));
  }
  if (end.back) add(card, 'Вернуть как было', () => back(card, false, [ok, summary, end]));
}

async function start(card, install){
  if (!api()) return;
  part(card, '.ailog').innerHTML = ''; begin(card);
  const r = await api().run_unity(card.dataset.unity, !!install);
  if (r && r.ok) return;
  clear(card); idle(card); card.classList.remove('began');
  if (r && r.need === 'package'){
    tell(card, r.message); part(card, '.airun').hidden = true;
    add(card, 'Добавить и продолжить', () => start(card, true), true);
    add(card, 'Не надо', () => { clear(card); idle(card); tell(card, ''); });
    return;
  }
  tell(card, '✕ ' + ((r && r.message) || 'Не получилось начать.'), 'bad');
}

async function back(card, sure, was){
  if (!api()) return;
  clear(card); busy(card, 'Возвращаю…'); tell(card, '');
  const r = await api().undo_unity(card.dataset.unity, sure);
  if (r && r.confirm){
    finish(card, ...was); card.querySelectorAll('.unbtn,.unnote').forEach(x => x.remove());
    tell(card, r.confirm); part(card, '.airun').hidden = true;
    add(card, 'Вернуть', () => back(card, true, was), true);
    add(card, 'Оставить как есть', () => finish(card, ...was));
    return;
  }
  if (!r || !r.ok){ finish(card, ...was); tell(card, '✕ ' + ((r && r.message) || 'Не получилось вернуть.'), 'bad'); return; }
  part(card, '.ailog').innerHTML = ''; clear(card); idle(card, 'Сделать в Unity'); tell(card, '↺ ' + r.message, 'ok');
  if (r.more) add(card, 'Вернуть и то, что было раньше', () => back(card, false, [true, r.message, {back: true}]));
}

async function wireCard(card){
  part(card, '.airun').onclick = () => start(card, false);
  if (!api() || !api().unity_card) return;
  const s = await api().unity_card(card.dataset.unity);
  if (!s || !s.log) return;
  part(card, '.ailog').innerHTML = '';
  for (const r of s.log){ say(card, r.say); for (const i of Object.keys(r.steps)) step(card, i, r.steps[i]); }
  if (s.running) begin(card); else if (s.end) finish(card, s.ok, s.summary, s.end);
}

app.unityWire = root => root.querySelectorAll('.aiunity[data-unity]').forEach(wireCard);
app.unitySay = (key, n, text) => all(key).forEach(c => { say(c, text); follow(c); });
app.unityStep = (key, n, i, s) => all(key).forEach(c => { step(c, i, s); follow(c); });
app.unityDone = (key, ok, summary, end) => all(key).forEach(c => { finish(c, ok, summary, end); follow(c); });

/* ---------- настройки: видно, только когда выбрана Unity ---------- */
const box = $('#sUnityBox'), state = $('#sUnityState'), link = $('#sUnityConnect');
function show(s){
  state.textContent = s.text || ''; state.className = s.state === 'ready' ? 'ok' : s.state === 'wait' ? '' : 'muted';
  link.hidden = s.state !== 'connect'; link.disabled = s.state === 'wait';
}
async function look(){
  const on = $('#sProgram').value === 'unity'; box.hidden = !on;
  if (!on || !api() || !api().unity_state) return;
  show({state: 'wait', text: 'Смотрю, открыта ли Unity…'}); show(await api().unity_state());
}
link.onclick = async () => {
  link.disabled = true;
  const r = await api().unity_connect();
  if (r && r.error){ link.disabled = false; toast(r.error, 6000); }
};
$('#sProgram').addEventListener('change', look);
app.unityState = show;
app.unitySettings = s => { $('#sUnitySee').checked = s.unity_see !== false; look(); };
window.unityForm = () => ({unity_see: $('#sUnitySee').checked});
})();
