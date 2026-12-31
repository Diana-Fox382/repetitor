/* Бабочка в шапке. Обычно сидит смирно, а взмахивает медленно и изредка, чтобы не отвлекать: раз в полминуты и только пока
   ты в этом окне, ничего не печатаешь и ответ не пишется. Идёт помидор: не шевелится совсем. Навели мышь: здоровается.
   Крылья рисуются по листу из 32 положений, от раскрытых до сложенных (img/butterfly.webp, собирает tools/butterfly.py).
   Свёрнутую в значок бабочку рисует сама программа (eye.py), у неё те же привычки. */
(() => {
const CELL = [236, 200], COLS = 8, STEPS = 32;   // как в eye_art.py
const SIZE = 48, FLAP = 2000;                    // место логотипа в шапке и сколько длится взмах
const REST = [22000, 45000], QUIET = 8000;       // сколько сидит между взмахами и сколько ждёт после последней клавиши
const brand = $('.brand'), logo = brand.querySelector('.app-logo'), box = el('canvas', 'wings');
const slow = matchMedia('(prefers-reduced-motion:reduce)');
const B = {cells: [], side: 0, shown: -1, from: 0, raf: 0, timer: 0, typed: -1e9, flaps: 0};
box.setAttribute('aria-hidden', 'true');
logo.after(box);

const sheet = new Image();
sheet.src = 'img/butterfly.webp';

async function prepare(){  // каждое положение крыльев своей картинкой, чтобы соседние с листа не подмешивались к краям
  B.cells = await Promise.all(Array.from({length: STEPS}, (_, i) =>
    createImageBitmap(sheet, i % COLS * CELL[0], Math.floor(i / COLS) * CELL[1], CELL[0], CELL[1])));
  fit();
  brand.classList.add('live');  // неподвижная картинка больше не нужна
}
function fit(){  // холст в точках экрана: окно могли перенести на монитор с другим масштабом
  const side = Math.round(SIZE * (window.devicePixelRatio || 1));
  if (!B.cells.length || side === B.side) return;
  box.width = box.height = B.side = side; B.shown = -1;
  draw(0);
}
function draw(fold){
  const n = Math.round(fold * (STEPS - 1)), c = box.getContext('2d'), high = B.side * CELL[1] / CELL[0];
  if (n === B.shown || !B.cells.length) return;
  B.shown = n;
  c.imageSmoothingQuality = 'high';
  c.clearRect(0, 0, B.side, B.side);
  c.drawImage(B.cells[n], 0, (B.side - high) / 2, B.side, high);
}
function step(now){
  const u = Math.max(0, now - B.from) / FLAP;  // кадр бывает и раньше, чем взмах заказали
  if (u >= 1 || document.hidden){ B.raf = 0; draw(0); plan(); return; }
  draw(Math.sin(Math.PI * Math.pow(u, .85)) ** 2);  // складывает чуть быстрее, чем раскрывает
  B.raf = requestAnimationFrame(step);
}
function flap(){
  if (B.raf || !B.cells.length || slow.matches || document.documentElement.dataset.theme === 'sis') return false;
  clearTimeout(B.timer); B.flaps++;
  B.from = performance.now(); B.raf = requestAnimationFrame(step);
  return true;
}
function plan(ms){
  clearTimeout(B.timer);
  B.timer = setTimeout(() => { if (!free() || !flap()) plan(); }, ms || REST[0] + Math.random() * (REST[1] - REST[0]));
}
function free(){  // взмах сейчас никого не отвлечёт
  const pomo = $('#bPomo'), work = pomo && pomo.dataset.kind === 'work' && pomo.dataset.status !== 'idle';
  return !document.hidden && document.hasFocus() && !S.busy && !work && performance.now() - B.typed > QUIET;
}
document.addEventListener('keydown', () => { B.typed = performance.now(); }, true);
[$('#bEye'), logo].forEach(e => e.addEventListener('pointerenter', () => flap()));
window.addEventListener('resize', fit);
sheet.decode().then(prepare).then(() => plan(1400)).catch(() => {});  // не загрузилась: останется неподвижный логотип
app.butterfly = {flap, free, state: B};
})();
