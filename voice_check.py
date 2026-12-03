"""Проверка голосовой части репетитора: библиотеки, видеокарта, микрофон, динамики и модели.

Запускается из install_voice.bat и check_voice.bat. Заодно скачивает все модели,
чтобы потом первый вопрос голосом не ждал загрузки.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

import speech_text  # noqa: E402
import voice  # noqa: E402

PHRASE = "Привет! Это проверка голоса репетитора. Если ты меня слышишь, всё работает."
HF_HINT = ("Если не скачивается с huggingface.co, впиши в config.json строку "
           "\"hf_endpoint\": \"https://hf-mirror.com\" и запусти check_voice.bat ещё раз.")
results: dict[str, bool] = {}


def title(text: str) -> None:
    print()
    print("=" * 64)
    print(text)
    print("=" * 64)


def ok(text: str) -> None:
    print("  [OK] " + text)


def warn(text: str) -> None:
    print("  [!]  " + text)


def bad(text: str) -> None:
    print("  [X]  " + text)


def note(text: str) -> None:
    print("       " + text)


def load_cfg() -> dict:
    try:
        return json.loads((APP_DIR / "config.json").read_text("utf-8-sig"))
    except Exception:
        return {}


def play(audio, sr: int) -> None:
    out = voice.SoundOut()
    try:
        out.play(voice.fade(audio, sr), sr, lambda: False)
        import numpy as np
        out.play(np.zeros(int(sr * 0.3), np.float32), sr, lambda: False)
    finally:
        out.close()


def step(name: str, fn) -> object:
    try:
        res = fn()
        results[name] = None if res == "skip" else True
        return res
    except KeyboardInterrupt:
        raise
    except Exception as e:
        results[name] = False
        bad(f"{type(e).__name__}: {e}")
        last = traceback.format_exc().strip().splitlines()
        for line in last[-4:-1]:
            note(line.strip())
        return None


def main() -> int:
    cfg = dict(voice.VOICE_DEFAULTS)
    cfg.update({k: v for k, v in load_cfg().items() if k in voice.VOICE_DEFAULTS and v is not None})
    voice.prepare_environment(str(cfg.get("hf_endpoint") or ""), quiet=False)

    title("1. Библиотеки")
    print(f"  Python {sys.version.split()[0]}: {sys.executable}")
    missing = voice.missing_packages()
    if missing:
        bad("не хватает: " + ", ".join(missing))
        note("Запусти install_voice.bat ещё раз и посмотри, на чём он останавливается.")
        return 1
    ok("все библиотеки на месте")
    note(f"Модели будут лежать здесь: {voice.MODELS_DIR}")

    title("2. Видеокарта")

    def gpu():
        import torch
        print(f"  torch {torch.__version__}, CUDA в сборке: {torch.version.cuda or 'нет'}")
        if torch.cuda.is_available():
            ok(f"видеокарта: {torch.cuda.get_device_name(0)}")
            return True
        if torch.version.cuda is None:
            warn("установлен torch без поддержки видеокарты: всё будет работать на процессоре, медленнее.")
        else:
            warn("видеокарта недоступна. Обнови драйвер NVIDIA с nvidia.com/drivers и перезагрузи компьютер.")
        return False

    step("gpu", gpu)

    title("3. Микрофон")
    heard = {"audio": None}

    def mic():
        import sounddevice as sd
        din = sd.query_devices(kind="input")
        dout = sd.query_devices(kind="output")
        print(f"  микрофон по умолчанию: {din['name']}")
        print(f"  динамики по умолчанию: {dout['name']}")
        print()
        print("  Скажи вслух вопрос, например: «Как сделать острый кончик у линии?»")
        print("  Слушаю до паузы в речи (до 10 секунд)…")
        stop = threading.Event()
        timer = threading.Timer(12, stop.set)
        timer.start()
        rec = voice.Recorder()
        try:
            audio = rec.record(stop, silence_ms=1200, no_speech_s=10)
        finally:
            timer.cancel()
        vad = rec.vad
        if vad is not None:
            note(f"фоновый шум {vad.noise or 0:.4f}, самый громкий момент {vad.peak:.3f}")
        if audio is None or not (vad and vad.started):
            warn("речь не услышана. Проверь, тот ли микрофон выбран по умолчанию в Параметрах Windows, "
                 "и не выключен ли доступ к микрофону для классических приложений.")
        else:
            ok(f"записано {len(audio) / 16000:.1f} с речи")
            heard["audio"] = audio
        if vad is not None and vad.peak < 0.02:
            warn("звук очень тихий: прибавь чувствительность микрофона в Параметрах звука Windows.")

    step("mic", mic)

    title("4. Озвучка (Silero)")
    spoken = {"audio": None}

    def tts():
        t = voice.SileroTTS(str(cfg.get("tts_speaker") or "aidar"), "cpu" if cfg.get("voice_device") == "cpu" else "auto")
        t.load(on_note=lambda n: print("  " + n))
        ok(f"модель {t.version}, диктор {t.speaker}, устройство {t.device}")
        note("дикторы: " + ", ".join(t.speakers))
        started = time.monotonic()
        audio = t.synth(speech_text.normalize_for_tts(PHRASE))
        ok(f"фраза синтезирована за {time.monotonic() - started:.1f} с, сейчас прозвучит обычным голосом")
        play(audio, t.SR)
        spoken["audio"] = audio

    step("tts", tts)

    title("5. Свой голос (RVC)")

    def rvc():
        voice.ensure_rmvpe(on_note=lambda n: print("  " + n))
        ok("модель высоты голоса rmvpe на месте")
        print("  загружаю HuBERT (основа для RVC; в первый раз скачивается около 360 МБ)…")
        from infer_rvc_python.main import FairseqHubertWrapper
        FairseqHubertWrapper("r3gm/hubert_base")
        ok("HuBERT на месте")
        files = voice.list_voice_files()
        model = cfg.get("rvc_model") or (files["models"][0] if len(files["models"]) == 1 else "")
        index = cfg.get("rvc_index") or (files["indexes"][0] if len(files["indexes"]) == 1 else "")
        if not model:
            warn("в папке voices пока нет модели .pth. Когда модель голоса будет готова, положи туда "
                 "её .pth и .index и запусти check_voice.bat ещё раз.")
            return "skip"
        path = voice.voice_path(model)
        if path is None:
            raise FileNotFoundError(f"не найден файл {model} в папке voices")
        conv = voice.RVCConverter(path, voice.voice_path(index) if index else None,
                                  int(cfg.get("rvc_pitch") or 0), float(cfg.get("rvc_index_rate") or 0.66),
                                  float(cfg.get("rvc_protect") or 0.33),
                                  "cpu" if cfg.get("voice_device") == "cpu" else "auto")
        conv.load(on_note=lambda n: print("  " + n))
        if conv.note:
            warn(conv.note)
        ok(f"модель {path.name} загружена ({'видеокарта' if conv.on_gpu else 'процессор'}), "
           f"индекс: {Path(index).name if index else 'нет'}")
        if spoken["audio"] is not None:
            started = time.monotonic()
            out, sr = conv.convert(spoken["audio"], voice.TTS_SR)
            ok(f"голос переделан за {time.monotonic() - started:.1f} с, сейчас прозвучит голосом модели")
            play(out, sr)
            note("Если голос ниже или выше нужного, поменяй «Высоту» в настройках репетитора (обычно от +2 до +5).")

    step("rvc", rvc)

    title("6. Распознавание речи (Whisper)")

    def stt():
        data = voice.read_check()
        for k in [k for k in data if k.startswith("whisper_gpu_")]:
            data.pop(k)  # проверяем видеокарту заново
        voice.CHECK_PATH.parent.mkdir(parents=True, exist_ok=True)
        voice.CHECK_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tr = voice.Transcriber(str(cfg.get("stt_model") or "auto"))
        desc = tr.load(on_note=lambda n: print("  " + n))
        ok(f"распознавание готово: {desc}")
        if heard["audio"] is not None:
            started = time.monotonic()
            text = tr.transcribe(heard["audio"])
            ok(f"за {time.monotonic() - started:.1f} с распознано: «{text or '(пусто)'}»")

    step("stt", stt)

    title("Итог")
    names = {"gpu": "видеокарта", "mic": "микрофон", "tts": "озвучка", "rvc": "свой голос", "stt": "распознавание"}
    for key, label in names.items():
        state = results.get(key)
        mark = "OK" if state else ("X " if state is False else "--")
        if key == "rvc" and state is None:
            label += " (модели пока нет)"
        print(f"  [{mark}] {label}")
    if any(results.get(k) is False for k in ("tts", "rvc", "stt")):
        print()
        note(HF_HINT)
    voice.write_check(checked_at=time.strftime("%Y-%m-%d %H:%M"))
    print()
    print("Подробности ошибок, если они были, видны выше. Окно можно закрыть.")
    return 0 if results.get("tts") and results.get("stt") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nПрервано.")
        sys.exit(1)
