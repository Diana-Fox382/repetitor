/* Свернуть окно в значок: щелчок по логотипу в шапке, а галочка в настройках включает запуск вместе с Windows. Сам значок
   рисует программа (eye.py): пока он на экране, эта страница спрятана. Как бабочка машет в шапке, написано в butterfly.js. */
(() => {
const btn = $('#bEye'), box = $('#sAuto'), note = $('#sAutoNote');

/* в теме «Special for sis» это черепок. data-eye: слово для бабочки | слово для черепка */
function words(theme){
  const skull = theme === 'sis' ? 1 : 0;
  document.querySelectorAll('[data-eye]').forEach(e => e.textContent = e.dataset.eye.split('|')[skull]);
  btn.title = skull ? 'Свернуть в черепок' : 'Свернуть в бабочку';
  btn.setAttribute('aria-label', btn.title);
}
$('#sTheme').addEventListener('change', () => words($('#sTheme').value));

btn.onclick = async () => {
  if (!api() || S.headDrag) return;  // за логотип окно тоже перетаскивают: это был не щелчок
  const r = btn.getBoundingClientRect(), k = window.devicePixelRatio || 1;
  btn.blur();
  if (!await api().eye_fold({x: (r.left + r.width / 2) * k, y: (r.top + r.height / 2) * k, size: r.width * k}))
    toast('Не получилось свернуть окно. Подробности в файле tutor.log.', 5000);
};

/* галочка показывает то, что записано в самой Windows, поэтому меняется сразу, без «Сохранить» */
async function autostart(on){
  if (!api() || !api().autostart) return;
  const r = await api().autostart(on === undefined ? null : on);
  if (r.error) toast(r.error, 7000);
  else if (on !== undefined) toast(r.on ? 'Готово. Проверить можно, перезагрузив компьютер.' : 'Больше сам не запустится', 3500);
  box.checked = !!r.on; box.disabled = !r.windows;
  note.textContent = r.other ? 'Сейчас вместе с Windows запускается другая копия: ' + r.other + '. Галочка переключит на эту.' : '';
}
box.onchange = () => autostart(box.checked);

app.eye = has => { btn.hidden = !has; words(S.info.theme); };
app.autostart = () => autostart();
})();
