/* Помодоро в окне: маленький таймер под полем ввода, панель над ним и плашка «время вышло».
   Отсчёт ведёт программа (pomodoro.py). Сюда приходит «сколько осталось», секунды досчитываем сами,
   поэтому таймер не врёт, даже если окно было свёрнуто. */
(() => {
const chip = $('#bPomo'), pop = $('#pmPop'), ask = $('#pmAsk'), go = $('#pmGo'), next = $('#pmNext');
const P = {st: null, at: 0, text: '', tip: '', slept: false, timer: 0, busy: false};
const newTip = () => P.tip = TIPS[Math.floor(Math.random() * TIPS.length)];
const NAMES = {focus: 'Работа', short: 'Перерыв', long: 'Длинный перерыв'};
const TIPS = ['Посмотри вдаль, в окно: глазам это полезно.', 'Встань и потянись.', 'Разомни кисти и пальцы, они поработали.',
              'Самое время налить чаю или воды.', 'Опусти плечи и расслабь шею.', 'Просто посиди с закрытыми глазами.'];

const mins = (n, one = 'минуту') => plural(n, one, 'минуты', 'минут');  // «позову через 1 минуту», «1 минута работы»
const clock = sec => Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
const passed = () => (performance.now() - P.at) / 1000;
function seconds(){  // сколько осталось, а после звонка сколько уже прошло
  const s = P.st;
  return s.status === 'run' ? Math.max(0, s.left - passed()) : s.status === 'ring' ? s.over + passed() : s.left;
}
const setText = (el, t) => { if (el.textContent !== t) el.textContent = t; };

/* ---------- звонок: мягкий колокольчик, в пиксельной теме восьмибитный ---------- */
function bell(up){  // вверх: пора за работу, вниз: пора отдохнуть
  if (!window.AudioContext) return;
  const c = bell.ctx || (bell.ctx = new AudioContext()), pixel = document.documentElement.dataset.theme === 'sis';
  const parts = pixel ? [[1, .2, .45]] : [[1, .2, 1.6], [2, .07, .9], [3.01, .03, .5], [5.4, .012, .2]];
  clearTimeout(bell.off);
  c.resume().then(() => {
    (up ? [523.25, 659.25, 783.99] : [783.99, 659.25, 523.25]).forEach((hz, i) => parts.forEach(([k, vol, len]) => {
      const t = c.currentTime + .05 + i * .24, o = c.createOscillator(), g = c.createGain();
      o.type = pixel ? 'square' : 'sine'; o.frequency.value = hz * k;
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(vol, t + .008); g.gain.exponentialRampToValueAtTime(.0001, t + len);
      o.connect(g).connect(c.destination); o.start(t); o.stop(t + len + .05);
    }));
    bell.off = setTimeout(() => c.suspend(), 3500);  // не держим звуковую карту между звонками
  }).catch(() => {});
}

/* ---------- что показывать ---------- */
function tick(){  // то, что меняется каждую секунду
  const s = P.st, idle = s.status === 'idle', ring = s.status === 'ring', sec = idle ? s.opts.focus * 60 : seconds();
  const t = ring ? '+' + clock(Math.floor(sec)) : clock(Math.ceil(sec));
  setText($('#pmTime'), t);
  setText($('#pmChip'), idle ? 'Помодоро' : t);
  const p = (idle ? 0 : ring ? 100 : 100 * (1 - sec / (s.total || 1))).toFixed(1) + '%';
  chip.style.setProperty('--p', p); pop.style.setProperty('--p', p);
  const work = s.work + (s.status === 'run' && s.phase === 'focus' ? Math.min(passed(), s.left) : 0), m = Math.floor(work / 60);
  const parts = [];
  if (s.done) parts.push(plural(s.done, 'помидор', 'помидора', 'помидоров'));
  if (m) parts.push([m >= 60 && Math.floor(m / 60) + '\u00a0ч', m % 60 && m % 60 + '\u00a0мин'].filter(Boolean).join('\u00a0'));
  setText($('#pmToday'), parts.length ? 'сегодня ' + parts.join(' · ') : '');
}
function subtitle(s){
  const rest = s.phase !== 'focus', o = s.opts;
  if (s.status === 'idle') return mins(o.focus, 'минута') + ' работы, потом ' + mins(o.short, 'минута') + ' отдыха';
  if (s.status === 'pause') return P.slept ? 'на паузе: компьютер спал' : 'на паузе';
  if (s.status === 'ring') return rest ? 'перерыв закончился' : 'время вышло';
  if (rest) return P.tip || newTip();
  return s.counted ? 'ещё чуть-чуть' : 'помидор ' + Math.min(s.series + 1, o.every) + ' из ' + o.every;
}
function draw(){
  const s = P.st, idle = s.status === 'idle', ring = s.status === 'ring', rest = s.phase !== 'focus';
  chip.hidden = false;
  [chip, pop, ask].forEach(e => { e.dataset.status = s.status; e.dataset.kind = rest ? 'rest' : 'work'; });
  setText($('#pmPhase'), idle ? 'Готова начать?' : NAMES[s.phase]);
  setText($('#pmSub'), subtitle(s));
  chip.title = idle ? 'Помодоро: работа кругами с перерывами' : NAMES[s.phase] + ', ' + subtitle(s);
  // помидоры серии: готовые, тот, что сейчас, и впереди
  const dots = $('#pmDots');
  dots.replaceChildren(...Array.from({length: s.opts.every}, (_, i) => {
    const d = document.createElement('i');
    d.className = i < s.series ? 'done' : i === s.series && !idle && !rest ? 'now' : '';
    return d;
  }));
  dots.setAttribute('aria-label', 'Готово помидоров: ' + Math.min(s.series, s.opts.every) + ' из ' + s.opts.every);
  go.textContent = {idle: 'Начать', run: 'Пауза', pause: 'Продолжить', ring: rest ? 'Работать' : 'Отдыхать'}[s.status];
  go.dataset.act = {idle: 'start', run: 'toggle', pause: 'toggle', ring: 'next'}[s.status];
  next.textContent = ring ? 'Ещё 5 минут' : rest ? 'К работе' : 'К перерыву';
  next.dataset.act = ring ? 'more' : 'next';
  next.hidden = $('#pmStop').hidden = idle;
  // плашка над полем ввода; когда открыта панель, те же кнопки уже в ней
  setText($('#pmAskText'), P.text || (rest ? 'Перерыв закончился. Продолжим?' : 'Время вышло. Отдохни ' + mins(s.opts[s.next]) + '.'));
  setText($('#pmAskGo'), go.textContent);
  ask.classList.toggle('show', ring && pop.hidden);
  document.querySelectorAll('[data-pm]').forEach(e => {
    const v = s.opts[e.dataset.pm];
    if (e.type === 'checkbox') e.checked = v; else if (e !== document.activeElement) e.value = v;
  });
  tick();
  clearInterval(P.timer);
  if (s.status === 'run' || ring) P.timer = setInterval(tick, 250);
}
function take(s, text){
  if (!s || !s.opts) return;
  P.st = s; P.at = performance.now();
  if (s.status !== 'ring') P.text = ''; else if (text) P.text = text;
  if (s.status !== 'pause') P.slept = false;
  draw();
}

/* ---------- кнопки ---------- */
async function act(name){
  if (!api() || P.busy) return;
  P.busy = true;
  try {
    const was = P.st, s = await api().pomo_do(name), begun = s.status === 'run' && (name === 'start' || name === 'next');
    if (begun) newTip();
    take(s);
    if (begun){
      closePop();
      toast(s.phase === 'focus' ? 'Начали. Позову через ' + mins(s.opts.focus) + '.' : 'Отдыхай ' + mins(s.opts[s.phase]) + '. ' + P.tip, 3600);
    } else if (name === 'stop' && was.status !== 'idle') closePop();
  } finally { P.busy = false; }
}
go.onclick = () => act(go.dataset.act);
next.onclick = () => act(next.dataset.act);
$('#pmStop').onclick = $('#pmAskStop').onclick = () => act('stop');
$('#pmAskGo').onclick = () => act('next');
$('#pmAskMore').onclick = () => act('more');

/* ---------- панель ---------- */
function place(){
  if (pop.hidden) return;
  const bottom = $('.composer').offsetHeight + 8;
  pop.style.bottom = bottom + 'px';
  pop.style.maxHeight = Math.max(160, window.innerHeight - bottom - $('.top').offsetHeight - 8) + 'px';
}
function openPop(){
  pop.hidden = false; chip.setAttribute('aria-expanded', 'true'); draw(); place(); go.focus({preventScroll: true});
  act('look');  // свежий счёт: окно могло быть открыто со вчера
}
function closePop(){
  if (pop.hidden) return;
  pop.hidden = true; chip.setAttribute('aria-expanded', 'false'); $('#pmNote').textContent = '';
  if (P.st) draw();
}
chip.onclick = () => { if (pop.hidden) openPop(); else closePop(); };
$('#pmCog').onclick = () => {
  const open = $('#pmOpts').hidden;
  $('#pmOpts').hidden = !open; $('#pmCog').setAttribute('aria-expanded', String(open));
  if (open) $('#pmOpts').scrollIntoView({block: 'nearest'});
};
document.addEventListener('mousedown', e => { if (!pop.hidden && !e.target.closest('#pmPop, #bPomo')) closePop(); });
document.addEventListener('keydown', e => {  // раньше общего Esc: он закрыл бы и настройки, и остановил бы голос
  if (e.key !== 'Escape' || pop.hidden) return;
  e.stopPropagation(); closePop(); chip.focus();
}, true);
new ResizeObserver(place).observe($('.composer'));
window.addEventListener('resize', place);

document.querySelectorAll('[data-pm]').forEach(e => e.addEventListener('change', async () => {
  const key = e.dataset.pm, box = e.type === 'checkbox', v = box ? e.checked : parseInt(e.value, 10);
  if (!api() || (!box && !Number.isFinite(v))){ e.value = P.st.opts[key]; return; }
  const s = await api().pomo_set({[key]: v});
  take(s);
  if (!box){
    e.value = s.opts[key];  // слишком большое или маленькое число программа поправила
    $('#pmNote').textContent = s.status === 'idle' ? '' : 'Новое время начнётся со следующей части, эта закончится как есть.';
  } else if (key === 'sound' && v) bell(false);  // дать послушать
}));

// программа сообщает, что что-то изменилось; ev: время вышло, компьютер спал
app.pomodoro = (s, ev) => {
  take(s, ev && ev.text);
  if (!ev) return;
  if (ev.sound) bell(ev.kind === 'break_end');
  if (ev.kind === 'slept'){ P.slept = true; draw(); toast('Компьютер спал, поэтому таймер встал на паузу', 4500); }
  else if (ev.text && s.status === 'run'){  // перешёл сам
    newTip(); draw(); toast(ev.text, 4500);
  }
};
})();
