# Проверки

Это проверки для разработки, репетитору они не нужны. Каждая запускается отдельно из корня репозитория, например `python tests/test_core.py`, и в конце пишет `fails: 0`, если всё в порядке.

- `test_core.py`: запросы к модели, картинки, разбор ответа на схемы и пометки
- `test_api.py`: связь окна с остальной программой, настройки
- `test_voice.py`: голосовой движок на поддельных Whisper, Silero и RVC
- `test_fish.py`: озвучка через Fish Audio на поддельном сервере
- `test_overlay.py`: пометки поверх экрана: рисование, привязка к снимку, окно Windows на подделке
- `test_illustrator.py`: скрипты для Illustrator: помощник REP на подделке Illustrator в node, запуск через PowerShell на подделке
- `test_mouse.py`: показ мышкой: проверка действий, движение на подделке мыши, цикл со снимками
- `test_window.py`: где появляется окно, если мониторов несколько и у них разный масштаб
- `preview.py`, `ui_behavior.py`, `ui_voice.py`, `preview_voice.py`, `ui_marks.py`, `ui_script.py`: интерфейс в браузере через Playwright, скриншоты складываются в `tests/out`. `ui_behavior.py` запускается после `preview.py`.

Что нужно: Python 3.10+, пакеты из `requirements.txt`, а ещё `numpy`, `soundfile` и `num2words`. Для проверок интерфейса нужен `playwright` (`python -m playwright install chromium`). Настоящие модели, микрофон и интернет не нужны: всё внешнее подменено.
