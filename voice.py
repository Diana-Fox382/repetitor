"""Голос репетитора.

Вопрос голосом:  микрофон -> faster-whisper -> текст.
Ответ голосом:   Silero (русский диктор) -> RVC-модель (тембр выбранного голоса) -> динамики.

Тяжёлые библиотеки (torch и компания) загружаются только в отдельном процессе голоса
(voicehost.py) и только когда нужны. Само окно берёт отсюда микрофон и мелочи.

Запуск с ключом --probe-whisper используется самим модулем: проверка видеокарты
для распознавания речи идёт в отдельном процессе, чтобы возможный сбой драйвера
не уронил окно репетитора.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path



class _Numpy:
    """numpy загружается при первом обращении: окну он нужен, только когда включают микрофон."""

    def __getattr__(self, name):
        global np
        import numpy
        np = numpy
        return getattr(numpy, name)


np = _Numpy()

APP_DIR = Path(__file__).resolve().parent
VOICES_DIR = APP_DIR / "voices"


def _is_ascii(path) -> bool:
    try:
        str(path).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _pick_models_dir() -> Path:
    """Часть библиотек (ctranslate2, faiss, torch.package) в Windows не открывает файлы
    по путям с русскими буквами. Если папка репетитора такая, модели кладём в ProgramData."""
    own = APP_DIR / "models"
    if _is_ascii(own) or sys.platform != "win32":
        return own
    base = Path(os.environ.get("ProgramData") or r"C:\ProgramData")
    return base / "repetitor" / "models" if _is_ascii(base) else own


MODELS_DIR = _pick_models_dir()
CHECK_PATH = MODELS_DIR / "voice_check.json"

log = logging.getLogger("voice")

SILERO_URLS = (
    "https://models.silero.ai/models/tts/ru/v5_6_ru.pt",
    "https://models.silero.ai/models/tts/ru/v5_5_ru.pt",
    "https://models.silero.ai/models/tts/ru/v4_ru.pt",
)
RMVPE_URL = "https://huggingface.co/r3gm/sonitranslate_voice_models/resolve/main/rmvpe.pt"
DEFAULT_SPEAKERS = ["aidar", "eugene", "baya", "kseniya", "xenia"]
TTS_SR = 48000

# что пробуем загрузить для распознавания речи: (модель, устройство, точность)
STT_CHOICES = {
    "auto": [("large-v3-turbo", "cuda", "float16"), ("small", "cpu", "int8")],
    "gpu": [("large-v3-turbo", "cuda", "float16")],
    "cpu": [("small", "cpu", "int8")],
    "cpu-medium": [("medium", "cpu", "int8")],
}
WHISPER_PROMPT = ("Вопрос про Adobe Illustrator: Pen Tool, Width Tool, Direct Selection, Stroke, Fill, "
                  "Layers, Pathfinder, Shape Builder, Live Corners, опорные точки, ручки, контур, "
                  "обводка, заливка, артборд.")
# подсказка распознаванию под программу: так Whisper лучше пишет термины
WHISPER_PROMPTS = {
    "illustrator": WHISPER_PROMPT,
    "photoshop": ("Вопрос про Adobe Photoshop: Layers, Brush Tool, Layer Mask, Clipping Mask, "
                  "Smart Object, Curves, Select and Mask, PSD, кисть, выделение, маска слоя, "
                  "обтравочная маска, смарт-объект, непрозрачность, режим наложения, ретушь."),
    "1c": ("Вопрос про 1С: Зарплата и управление персоналом: начисление зарплаты и взносов, НДФЛ, "
           "больничный лист, отпуск, отпускные, табель, ведомость в банк, аванс, премия, удержания, "
           "приём на работу, кадровый перевод, увольнение, перерасчёт, СНИЛС, СФР, 6-НДФЛ, РСВ, ЕФС-1, "
           "персонифицированные сведения, уведомление об исчисленных налогах."),
    "unity": ("Вопрос про Unity: Hierarchy, Inspector, Scene, Game, Console, GameObject, Prefab, Rigidbody, Collider, "
              "Transform, Animator, Canvas, Package Manager, скрипт на C#, префаб, коллайдер, компонент, корутина, "
              "спрайт, материал, шейдер, сцена, режим Play, ошибка в консоли."),
    # свободный режим: обычная речь, без словаря программы; фраза с запятыми и вопросом учит ставить знаки
    "free": "Привет! Слушай, у меня вопрос: как лучше сделать, чтобы всё получилось?",
}
# Whisper иногда «слышит» в тишине титры из видео
_HALLUCINATIONS = re.compile(r"субтитр|продолжение следует|спасибо за просмотр|подписывайтесь|"
                             r"dimatorzok|редактор субтитров|корректор|amara\.org", re.I)

PACKAGES = (  # (модуль, пакет pip, для чего)
    ("numpy", "numpy", "all"), ("torch", "torch", "all"), ("sounddevice", "sounddevice", "all"),
    ("faster_whisper", "faster-whisper", "stt"), ("num2words", "num2words", "tts"),
    ("infer_rvc_python", "infer-rvc-python", "rvc"), ("faiss", "faiss-cpu", "rvc"),
    ("pyworld", "pyworld", "rvc"), ("parselmouth", "praat-parselmouth", "rvc"),
    ("torchcrepe", "torchcrepe", "rvc"), ("librosa", "librosa", "rvc"), ("resampy", "resampy", "rvc"),
    ("transformers", "transformers", "rvc"), ("ffmpeg", "ffmpeg-python", "rvc"),
    ("soundfile", "soundfile", "rvc"),
)


def missing_packages(groups=("all", "stt", "tts", "rvc")) -> list[str]:
    return [pip for mod, pip, group in PACKAGES
            if group in groups and importlib.util.find_spec(mod) is None]


def prepare_environment(hf_endpoint: str = "", quiet: bool = True) -> None:
    """Куда складывать модели и как вести себя библиотекам. Вызывать до импорта torch."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ
    env.setdefault("HF_HOME", str(MODELS_DIR / "hf"))
    env.setdefault("TORCH_HOME", str(MODELS_DIR / "torch"))
    # модели голосов часто скачивают из интернета: torch.load читает из них только веса,
    # никакой код из файла выполниться не может
    env.pop("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", None)
    env["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "1"
    env.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")            # torch и ctranslate2 несут свой OpenMP
    env.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    env.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    env.setdefault("TOKENIZERS_PARALLELISM", "false")
    if quiet:
        env.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        env.setdefault("TQDM_DISABLE", "1")
    if hf_endpoint and hf_endpoint.strip():
        env["HF_ENDPOINT"] = hf_endpoint.strip().rstrip("/")
        hub = sys.modules.get("huggingface_hub.constants")
        if hub is not None:  # библиотека уже загружена: подменяем адрес на лету
            try:
                hub.ENDPOINT = env["HF_ENDPOINT"]
                hub.HUGGINGFACE_CO_URL_TEMPLATE = env["HF_ENDPOINT"] + "/{repo_id}/resolve/{revision}/{filename}"
            except Exception:
                pass


def hf_url(url: str) -> str:
    """Ссылка на huggingface.co с учётом зеркала из настроек."""
    base = os.environ.get("HF_ENDPOINT", "").rstrip("/")
    return url.replace("https://huggingface.co", base, 1) if base else url


_DLL_HANDLES: list = []


def prepare_cuda_dlls() -> None:
    """ctranslate2 (движок faster-whisper) ищет cuBLAS 12 и cuDNN 9. Они уже лежат
    внутри torch: подгружаем torch первым и показываем Windows его папку lib."""
    if sys.platform != "win32":
        return
    try:
        import torch
    except Exception:
        return
    lib = Path(torch.__file__).resolve().parent / "lib"
    if lib.is_dir() and str(lib) not in os.environ.get("PATH", ""):
        try:
            _DLL_HANDLES.append(os.add_dll_directory(str(lib)))
        except Exception:
            pass
        os.environ["PATH"] = str(lib) + os.pathsep + os.environ.get("PATH", "")


def cuda_available() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def gpu_name() -> str:
    try:
        import torch
        return torch.cuda.get_device_name(0) if torch.cuda.is_available() else ""
    except Exception:
        return ""


def download(url: str, dest: Path, on_progress=None, timeout: float = 60) -> Path:
    """Скачивает файл целиком во временный .part и только потом переименовывает."""
    import requests
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    with requests.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done, last = 0, 0.0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if on_progress and time.monotonic() - last > 0.5:
                    last = time.monotonic()
                    on_progress(done, total)
    if total and tmp.stat().st_size < total:
        raise IOError("файл скачался не полностью")
    os.replace(tmp, dest)
    return dest


def read_check() -> dict:
    try:
        return json.loads(CHECK_PATH.read_text("utf-8"))
    except Exception:
        return {}


def write_check(**values) -> None:
    data = read_check()
    data.update(values)
    try:
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        CHECK_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        log.exception("write voice_check.json")


def list_voice_files() -> dict:
    """Модели RVC (.pth) и индексы (.index) из папки voices, включая подпапки."""
    VOICES_DIR.mkdir(parents=True, exist_ok=True)

    def rel(p: Path) -> str:
        return p.relative_to(VOICES_DIR).as_posix()

    models = sorted(rel(p) for p in VOICES_DIR.rglob("*.pth") if p.is_file())
    indexes = sorted(rel(p) for p in VOICES_DIR.rglob("*.index") if p.is_file())
    return {"models": models, "indexes": indexes}


def voice_path(name: str) -> Path | None:
    """Имя из настроек -> полный путь (абсолютные пути тоже понимаем)."""
    if not name:
        return None
    p = Path(name)
    if not p.is_absolute():
        p = VOICES_DIR / name
    return p if p.is_file() else None


def resample(audio, sr_from: int, sr_to: int):
    if sr_from == sr_to or len(audio) == 0:
        return np.asarray(audio, dtype=np.float32)
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(sr_from), int(sr_to))
        return resample_poly(audio, int(sr_to) // g, int(sr_from) // g).astype(np.float32)
    except Exception:
        n = max(1, int(round(len(audio) * sr_to / sr_from)))
        x = np.linspace(0, len(audio) - 1, n)
        return np.interp(x, np.arange(len(audio)), audio).astype(np.float32)


def stretch(audio, sr: int, tempo: float):
    """Быстрее (tempo > 1) или медленнее, не меняя высоты: звук режется на кусочки по 40 мс и складывается заново,
    а место каждого подбирается так, чтобы волна продолжалась ровно (WSOLA)."""
    x = np.asarray(audio, dtype=np.float32)
    hop, seek = int(sr * 0.02), int(sr * 0.012)
    if abs(tempo - 1.0) < 0.005 or len(x) < 4 * hop:
        return x
    n, size = 2 * hop, int(len(x) / tempo)
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)).astype(np.float32)
    x = np.concatenate([np.zeros(seek + hop, np.float32), x, np.zeros(n + seek + hop, np.float32)])
    frames = size // hop + 2
    out = np.zeros((frames + 1) * hop, np.float32)
    start = seek
    for k in range(frames):
        if k:
            at = min(seek + int(k * hop * tempo), len(x) - n - seek)
            wave = x[start + hop:start + n]                     # как звук шёл бы дальше сам
            area = x[at - seek:at + seek + hop]
            power = np.cumsum(np.concatenate([[0.0], area.astype(np.float64) ** 2]))
            score = np.correlate(area, wave, "valid") / np.sqrt(power[hop:] - power[:-hop] + 1e-6)
            start = at - seek + int(np.argmax(score))
        out[k * hop:k * hop + n] += x[start:start + n] * win
    return out[hop:hop + size]


def tune(audio, sr: int, pitch: float = 0.0, speed: float = 1.0):
    """Готовая речь выше или ниже на pitch полутонов и быстрее или медленнее в speed раз."""
    pitch, speed = max(-12.0, min(12.0, _num(pitch, 0.0))), max(0.5, min(2.0, _num(speed, 1.0)))
    ratio = 1.0
    if abs(pitch) >= 0.01:
        f = Fraction(2 ** (pitch / 12)).limit_denominator(100)   # играем быстрее или медленнее: высота меняется вместе с темпом
        audio, ratio = resample(audio, f.numerator, f.denominator), float(f)
    return stretch(audio, sr, speed / ratio)                     # а темп возвращаем к нужному


def fade(audio, sr: int, ms: float = 8.0):
    """Плавные края, чтобы между фразами не щёлкало."""
    n = min(len(audio) // 2, int(sr * ms / 1000))
    if n > 1:
        audio = np.array(audio, dtype=np.float32, copy=True)
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[:n] *= ramp
        audio[-n:] *= ramp[::-1]
    return audio


# --------------------------------------------------------------------------
# Микрофон
# --------------------------------------------------------------------------

class EnergyVAD:
    """Простое определение «заговорила / замолчала» по громкости."""

    def __init__(self, sr: int, silence_ms: int = 1200, no_speech_s: float = 8.0,
                 max_s: float = 60.0, min_speech_ms: int = 150):
        self.sr = sr
        self.silence_s = silence_ms / 1000
        self.no_speech_s = no_speech_s
        self.max_s = max_s
        self.min_speech_s = min_speech_ms / 1000
        self.noise: float | None = None
        self.t = 0.0
        self.loud = 0.0
        self.quiet = 0.0
        self.cand = 0.0
        self.started = False
        self.start_t: float | None = None
        self.last_speech_t: float | None = None
        self.peak = 0.0
        self.level = 0.0

    def thresholds(self) -> tuple[float, float]:
        n = self.noise or 0.0
        return max(0.006, n * 3.0), max(0.004, n * 2.0)

    def push(self, frame) -> str:
        """Возвращает wait, speech, end (замолчала), timeout (так и не заговорила) или max."""
        dur = len(frame) / self.sr
        rms = float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if len(frame) else 0.0
        self.peak = max(self.peak, rms)
        self.level = rms
        t0, self.t = self.t, self.t + dur
        if self.noise is None:
            self.noise = min(rms, 0.01)  # если заговорила сразу, не считаем голос шумом
        on, off = self.thresholds()
        if not self.started:
            if rms > on:
                if self.loud == 0.0:
                    self.cand = t0
                self.loud += dur
                if self.loud >= self.min_speech_s:
                    self.started = True
                    self.start_t = self.cand
                    self.last_speech_t = self.t
                    return "speech"
            else:
                self.loud = 0.0
                # шум отслеживаем: вниз сразу, вверх медленно
                self.noise = rms if rms < self.noise else self.noise * 0.95 + rms * 0.05
            return "timeout" if self.t >= self.no_speech_s else "wait"
        if rms > off:
            self.quiet = 0.0
            self.last_speech_t = self.t
        else:
            self.quiet += dur
            if self.quiet >= self.silence_s:
                return "end"
        return "max" if self.t >= self.max_s else "speech"


class Recorder:
    def __init__(self, device=None):
        self.device = device
        self.vad: EnergyVAD | None = None

    def record(self, stop_event: threading.Event, silence_ms: int = 1200,
               no_speech_s: float = 8.0, max_s: float = 60.0, stream_factory=None):
        """Пишет с микрофона до паузы в речи или до stop_event. Возвращает 16 кГц моно или None."""
        q: queue.Queue = queue.Queue()

        def callback(indata, frames, t, status):
            q.put(indata[:, 0].copy())

        stream, sr, last_err = None, 16000, None
        if stream_factory is not None:  # для проверок без настоящего микрофона
            stream, sr = stream_factory(callback)
        else:
            import sounddevice as sd
            for rate in (16000, None):
                try:
                    if rate is None:
                        rate = int(sd.query_devices(self.device, "input")["default_samplerate"])
                    stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32",
                                            blocksize=int(rate * 0.03), device=self.device,
                                            callback=callback)
                    sr = rate
                    break
                except Exception as e:
                    last_err = e
            if stream is None:
                raise RuntimeError(f"микрофон не открылся ({last_err})")
        vad = self.vad = EnergyVAD(sr, silence_ms, no_speech_s, max_s)
        chunks = []
        began = time.monotonic()
        with stream:
            while not stop_event.is_set():
                try:
                    frame = q.get(timeout=0.25)
                except queue.Empty:
                    if not chunks and time.monotonic() - began > 3:
                        raise RuntimeError("микрофон не присылает звук")
                    continue
                chunks.append(frame)
                if vad.push(frame) in ("end", "timeout", "max"):
                    break
        if not chunks:
            return None
        if vad.peak == 0.0:
            raise RuntimeError("микрофон присылает полную тишину. Проверь в Параметрах Windows: "
                               "Конфиденциальность, Микрофон, доступ для классических приложений")
        audio = np.concatenate(chunks)
        if vad.started:
            a = max(0, int((vad.start_t - 0.3) * sr))
            b = min(len(audio), int((vad.last_speech_t + 0.45) * sr))
            audio = audio[a:b]
        if len(audio) < int(0.3 * sr):
            return None
        return resample(audio, sr, 16000)


# --------------------------------------------------------------------------
# Распознавание речи
# --------------------------------------------------------------------------

def clean_transcript(text: str) -> str:
    parts = re.split(r"(?<=[.!?…])\s+", (text or "").strip())
    kept = [p for p in parts if p and not _HALLUCINATIONS.search(p)]
    out = " ".join(kept).strip()
    return out if re.search(r"\w", out) else ""


def whisper_local_path(name: str) -> str:
    """Скачивает модель Whisper (если ещё нет) и возвращает путь к папке."""
    from faster_whisper.utils import download_model
    return download_model(name, cache_dir=str(MODELS_DIR / "whisper"))


def probe_whisper_gpu(model_dir: str, timeout: float = 600) -> bool:
    """Пробуем Whisper на видеокарте в отдельном процессе: если драйвер или библиотеки
    CUDA не подойдут, упадёт только этот процесс, а не окно репетитора."""
    if not cuda_available():
        return False
    out = MODELS_DIR / "probe_result.txt"
    try:
        out.unlink()
    except FileNotFoundError:
        pass
    cmd = [sys.executable, str(Path(__file__).resolve()), "--probe-whisper", model_dir, str(out)]
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        with open(MODELS_DIR / "probe.log", "a", encoding="utf-8") as logf:
            r = subprocess.run(cmd, stdout=logf, stderr=logf, timeout=timeout,
                               creationflags=flags, cwd=str(APP_DIR))
        ok = r.returncode == 0 and out.exists() and out.read_text("utf-8").strip() == "OK"
    except Exception:
        log.exception("probe whisper")
        ok = False
    log.info("whisper on GPU: %s", "ok" if ok else "not available")
    return ok


def _probe_main(model_dir: str, out_path: str) -> int:
    prepare_environment()
    prepare_cuda_dlls()
    from faster_whisper import WhisperModel
    model = WhisperModel(model_dir, device="cuda", compute_type="float16")
    noise = (np.random.default_rng(0).standard_normal(16000) * 0.003).astype(np.float32)
    segments, _ = model.transcribe(noise, language="ru", beam_size=1)
    list(segments)
    Path(out_path).write_text("OK", "utf-8")
    return 0


class Transcriber:
    def __init__(self, choice: str = "auto"):
        self.choice = choice if choice in STT_CHOICES else "auto"
        self.model = None
        self.desc = ""
        self.lock = threading.Lock()

    def load(self, on_note=None) -> str:
        prepare_cuda_dlls()
        from faster_whisper import WhisperModel
        errors = []
        for name, device, ctype in STT_CHOICES[self.choice]:
            try:
                key = f"whisper_gpu_{name}"
                if device == "cuda":
                    if not cuda_available():
                        errors.append(f"{name}: видеокарта недоступна для torch")
                        continue
                    if read_check().get(key) is False:
                        errors.append(f"{name}: видеокарта не прошла проверку")
                        continue
                if on_note:
                    on_note(f"загружаю распознавание речи ({name}; в первый раз модель скачивается)…")
                path = whisper_local_path(name)
                if device == "cuda" and read_check().get(key) is None:
                    if on_note:
                        on_note("проверяю распознавание речи на видеокарте…")
                    ok = probe_whisper_gpu(path)
                    write_check(**{key: ok})
                    if not ok:
                        errors.append(f"{name}: видеокарта не прошла проверку")
                        continue
                threads = max(2, min(8, (os.cpu_count() or 4) // 2))
                self.model = WhisperModel(path, device=device, compute_type=ctype, cpu_threads=threads)
                self.desc = f"{name}, {'видеокарта' if device == 'cuda' else 'процессор'}"
                log.info("whisper loaded: %s", self.desc)
                return self.desc
            except Exception as e:
                log.exception("whisper %s %s", name, device)
                errors.append(f"{name}: {e}")
        raise RuntimeError("распознавание речи не загрузилось: " + "; ".join(errors))

    def transcribe(self, audio, prompt: str | None = None) -> str:
        with self.lock:
            segments, _info = self.model.transcribe(
                audio, language="ru", beam_size=5, vad_filter=True, initial_prompt=prompt or WHISPER_PROMPT,
                condition_on_previous_text=False, without_timestamps=True)
            text = " ".join(s.text.strip() for s in segments)
        return clean_transcript(text)


# --------------------------------------------------------------------------
# Синтез речи: Silero + RVC
# --------------------------------------------------------------------------

class SileroTTS:
    SR = TTS_SR

    def __init__(self, speaker: str = "aidar", device: str = "auto"):
        self.speaker = speaker
        self.device = device
        self.model = None
        self.speakers = list(DEFAULT_SPEAKERS)
        self.version = ""

    def load(self, on_note=None) -> None:
        import torch
        import torch.package  # noqa: F401
        path, errors = None, []
        for url in SILERO_URLS:
            dest = MODELS_DIR / ("silero_" + url.rsplit("/", 1)[-1])
            if dest.exists() and dest.stat().st_size > 1_000_000:
                path = dest
                break
            try:
                if on_note:
                    on_note("скачиваю русский голос Silero…")
                path = download(url, dest)
                break
            except Exception as e:
                errors.append(f"{url.rsplit('/', 1)[-1]}: {e}")
        if path is None:
            raise RuntimeError("не скачался голос Silero (" + "; ".join(errors) + ")")
        self.version = path.stem.replace("silero_", "")
        if torch.get_num_threads() > 6:
            torch.set_num_threads(6)
        model = torch.package.PackageImporter(str(path)).load_pickle("tts_models", "model")
        dev = "cuda" if self.device == "auto" and cuda_available() else (
            "cpu" if self.device == "auto" else self.device)
        try:
            model.to(torch.device(dev))
        except Exception:
            log.exception("silero to %s", dev)
            dev = "cpu"
            model.to(torch.device("cpu"))
        self.device = dev
        self.model = model
        names = [s for s in (getattr(model, "speakers", None) or []) if s != "random"]
        if names:
            self.speakers = names
        self.set_speaker(self.speaker)
        try:
            self.synth("Проверка.")  # первая фраза всегда медленная, делаем её сейчас
        except Exception:
            if dev == "cpu":
                raise
            log.exception("silero on %s, switching to cpu", dev)
            model.to(torch.device("cpu"))
            self.device = "cpu"
            self.synth("Проверка.")

    def set_speaker(self, name: str) -> None:
        if name in self.speakers:
            self.speaker = name
        else:
            self.speaker = next((s for s in ("aidar", "eugene") if s in self.speakers), self.speakers[0])

    def synth(self, text: str):
        kw = dict(text=text, speaker=self.speaker, sample_rate=self.SR, put_accent=True, put_yo=True)
        try:
            audio = self.model.apply_tts(**kw, put_stress_homo=True, put_yo_homo=True)
        except TypeError:  # у старых версий модели нет этих флагов
            audio = self.model.apply_tts(**kw)
        return audio.detach().float().cpu().numpy().astype(np.float32).reshape(-1)


def ensure_rmvpe(on_note=None) -> Path:
    dest = MODELS_DIR / "rmvpe.pt"
    if not (dest.exists() and dest.stat().st_size > 1_000_000):
        if on_note:
            on_note("скачиваю модель высоты голоса (rmvpe)…")
        download(hf_url(RMVPE_URL), dest)
    return dest


class RVCConverter:
    """Меняет тембр готовой речи на голос из RVC-модели (.pth + .index)."""

    def __init__(self, model_path: Path, index_path: Path | None = None, pitch: int = 0,
                 index_rate: float = 0.66, protect: float = 0.33, device: str = "auto"):
        self.model_path = Path(model_path)
        self.index_path = Path(index_path) if index_path else None
        self.pitch = int(pitch)
        self.index_rate = float(index_rate)
        self.protect = float(protect)
        self.device = device
        self.loader = None
        self.lock = threading.Lock()
        self.on_gpu = False
        self.note = ""
        self._model_file = self.model_path
        self._index_file = self.index_path

    def load(self, on_note=None) -> None:
        rmvpe = ensure_rmvpe(on_note)
        if on_note:
            on_note("загружаю модель голоса…")
        self._model_file, self._index_file = self.prepare_files()
        from infer_rvc_python import BaseLoader
        only_cpu = self.device == "cpu" or not cuda_available()
        self.loader = BaseLoader(only_cpu=only_cpu, hubert_path=None, rmvpe_path=str(rmvpe))
        self.on_gpu = not only_cpu
        self.configure(self.pitch, self.index_rate, self.protect)
        # прогрев: заодно скачивается HuBERT и сразу видно, если модель не подходит
        warm = (np.random.default_rng(0).standard_normal(TTS_SR // 2) * 0.01).astype(np.float32)
        self.convert(warm, TTS_SR)

    def prepare_files(self) -> tuple[Path, Path | None]:
        """Проверяет модель и при необходимости готовит совместимую копию."""
        import torch
        try:
            cpt = torch.load(str(self.model_path), map_location="cpu", weights_only=True)
        except Exception as e:
            if "weights only" in str(e).lower() or "weights_only" in str(e).lower():
                raise RuntimeError(f"{self.model_path.name} содержит не только веса модели. Такие файлы "
                                   "могут запускать чужой код, поэтому репетитор его не открывает") from e
            raise RuntimeError(f"{self.model_path.name} не читается: файл повреждён или это не модель RVC") from e
        if not isinstance(cpt, dict) or "weight" not in cpt or "config" not in cpt:
            raise RuntimeError(f"{self.model_path.name} не похож на готовую модель RVC. Нужен файл "
                               "вида имя_300e_1234s.pth из Applio\\logs\\имя, а не G_*.pth или D_*.pth")
        vocoder = str(cpt.get("vocoder") or "HiFi-GAN")
        if vocoder.replace("-", "").replace(" ", "").lower() != "hifigan":
            raise RuntimeError(f"модель обучена с вокодером {vocoder}, а здесь работает только HiFi-GAN "
                               "(в Applio: Architecture RVC, Vocoder HiFi-GAN)")
        emb = str(cpt.get("embedder_model") or "contentvec")
        if emb.lower() not in ("contentvec", "hubert", "hubert_base"):
            self.note = (f"модель обучена с эмбеддером {emb}, а репетитор использует contentvec: "
                         "голос может звучать хуже")
        cache = MODELS_DIR / "rvc_cache"
        model_file = self.model_path
        weights = cpt["weight"]
        if any(".parametrizations.weight.original" in k for k in weights):
            # новое название слоёв -> старое, которое понимает infer-rvc-python
            cpt["weight"] = {k.replace(".parametrizations.weight.original0", ".weight_g")
                              .replace(".parametrizations.weight.original1", ".weight_v"): v
                             for k, v in weights.items()}
            cache.mkdir(parents=True, exist_ok=True)
            model_file = cache / (self.model_path.stem + "_legacy.pth")
            torch.save(cpt, str(model_file))
        index_file = self.index_path
        if index_file and not _is_ascii(index_file):  # faiss не открывает русские пути
            cache.mkdir(parents=True, exist_ok=True)
            import hashlib
            tag = hashlib.md5(str(index_file).encode("utf-8")).hexdigest()[:12]
            copy = cache / f"index_{tag}.index"
            if not copy.exists() or copy.stat().st_size != index_file.stat().st_size:
                import shutil
                shutil.copyfile(index_file, copy)
            index_file = copy
        return model_file, index_file

    def configure(self, pitch: int, index_rate: float, protect: float | None = None) -> None:
        self.pitch, self.index_rate = int(pitch), float(index_rate)
        if protect is not None:
            self.protect = float(protect)
        with self.lock:
            self.loader.apply_conf(
                tag="voice", file_model=str(self._model_file), pitch_algo="rmvpe",
                pitch_lvl=self.pitch, file_index=str(self._index_file) if self._index_file else "",
                index_influence=self.index_rate, respiration_median_filtering=3,
                envelope_ratio=0.25, consonant_breath_protection=self.protect, resample_sr=0)

    def convert(self, audio, sr: int):
        with self.lock:
            out, out_sr = self.loader.generate_from_cache(
                audio_data=(np.asarray(audio, dtype=np.float32), int(sr)), tag="voice")
        return np.asarray(out, dtype=np.float32).reshape(-1) / 32768.0, int(out_sr)


# --------------------------------------------------------------------------
# Fish Audio: готовые голоса из их библиотеки, синтез через интернет
# --------------------------------------------------------------------------

_FISH_ID = re.compile(r"([0-9a-f]{32})", re.I)


def fish_voice_id(value: str) -> str:
    """ID голоса из ссылки вида fish.audio/m/<id> или из самого ID."""
    m = _FISH_ID.search(value or "")
    return m.group(1).lower() if m else ""


def parse_wav(data: bytes):
    """WAV -> (float32 моно, частота). Терпит неверный размер данных в заголовке:
    так бывает, когда сервер отдаёт WAV потоком."""
    import struct
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("ответ не похож на WAV")
    pos, fmt = 12, None
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = pos + 8
        if cid == b"fmt ":
            tag, ch, sr, _rate, _align, bits = struct.unpack("<HHIIHH", data[body:body + 16])
            if tag == 0xFFFE and size >= 26:  # WAVE_FORMAT_EXTENSIBLE: настоящий формат дальше
                tag = struct.unpack("<H", data[body + 24:body + 26])[0]
            fmt = (tag, max(1, ch), sr, bits)
        elif cid == b"data":
            if fmt is None:
                raise ValueError("в WAV нет описания формата")
            end = len(data) if size in (0, 0xFFFFFFFF) or body + size > len(data) else body + size
            raw = data[body:end]
            tag, ch, sr, bits = fmt
            if tag == 3 and bits == 32:
                x = np.frombuffer(raw[:len(raw) // 4 * 4], "<f4").astype(np.float32)
            elif tag == 1 and bits == 16:
                x = np.frombuffer(raw[:len(raw) // 2 * 2], "<i2").astype(np.float32) / 32768.0
            elif tag == 1 and bits == 32:
                x = (np.frombuffer(raw[:len(raw) // 4 * 4], "<i4") / 2147483648.0).astype(np.float32)
            elif tag == 1 and bits == 24:
                n = len(raw) // 3
                b = np.frombuffer(raw[:n * 3], np.uint8).reshape(n, 3).astype(np.int32)
                v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
                x = (np.where(v >= 1 << 23, v - (1 << 24), v) / 8388608.0).astype(np.float32)
            elif tag == 1 and bits == 8:
                x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
            else:
                raise ValueError(f"неизвестный формат WAV (код {tag}, {bits} бит)")
            if ch > 1:
                x = x[:len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
            return np.ascontiguousarray(x, dtype=np.float32), int(sr)
        if size == 0xFFFFFFFF:
            break
        pos = body + size + (size & 1)
    raise ValueError("в WAV нет звука")


class FishError(RuntimeError):
    pass


class FishTTS:
    """Озвучка голосом из библиотеки Fish Audio. Модель s3-pro-free бесплатная
    (в пределах честного использования), нужен только ключ API."""

    URL = "https://api.fish.audio/v1/tts"
    SR = 44100

    def __init__(self, api_key: str, voice: str, model: str = "s3-pro-free", speed: float = 1.0,
                 url: str | None = None, pitch: float = 0.0):
        self.api_key = (api_key or "").strip()
        self.voice_id = fish_voice_id(voice)
        self.model = (model or "s3-pro-free").strip()
        self.speed, self.pitch = speed, pitch
        self.url = url or self.URL
        self.device = "интернет"
        self._sample = ("", None)  # последняя проба: одну и ту же речь сравнивают с разной высотой и темпом

    def load(self, on_note=None) -> None:
        if not self.api_key:
            raise FishError("не вписан ключ API Fish Audio")
        if not self.voice_id:
            raise FishError("не указан голос: вставь ссылку на его страницу на fish.audio")
        if on_note:
            on_note("проверяю голос на Fish Audio…")
        self.synth("Проверка.")

    # Бесплатных моделей две. Если выбранную сервер не принял (ответ 402: просит
    # оплату), стоит попробовать вторую. Незнакомое имя он молча заменяет платной.
    FREE_MODELS = ("s3-pro-free", "s2.1-pro-free")

    def _post(self, body: dict, model: str):
        import requests
        headers = {"Authorization": f"Bearer {self.api_key}", "model": model}
        try:
            return requests.post(self.url, json=body, headers=headers, timeout=(10, 90))
        except requests.RequestException as e:
            raise FishError(f"нет связи с Fish Audio ({type(e).__name__})") from e

    def synth(self, text: str):
        return tune(self.raw(text), self.SR, self.pitch, self.speed)

    def sample(self, text: str, pitch: float, speed: float):
        """Проба с другой высотой и темпом. Речь приходит с сервера один раз, дальше меняется только обработка."""
        if self._sample[0] != text:
            self._sample = (text, self.raw(text))
        return tune(self._sample[1], self.SR, pitch, speed)

    def raw(self, text: str):
        """Речь, как её прислал сервер. Высоты у него нет совсем, а другую скорость бесплатные модели не принимают
        (ответ 400), поэтому и то и другое делается уже здесь, см. tune."""
        body = {"text": text, "reference_id": self.voice_id, "format": "wav", "sample_rate": self.SR,
                "latency": "normal", "normalize": True}
        r = self._post(body, self.model)
        if r.status_code == 402 and self.model in self.FREE_MODELS:
            alt = next(m for m in self.FREE_MODELS if m != self.model)
            r2 = self._post(body, alt)
            if r2.status_code == 200:
                log.info("Fish Audio: бесплатная модель %s не принята, работает %s", self.model, alt)
                self.model, r = alt, r2
        if r.status_code != 200:
            raise FishError(self._explain(r))
        try:
            audio, sr = parse_wav(r.content)
        except ValueError as e:
            raise FishError(f"Fish Audio прислал непонятный ответ: {e}") from e
        return resample(audio, sr, self.SR) if sr != self.SR else audio

    def _explain(self, r) -> str:
        try:
            msg = str((r.json() or {}).get("message") or "")
        except Exception:
            msg = (r.text or "")[:200]
        code = r.status_code
        if code == 401:
            return "ключ API не подошёл: проверь, что он скопирован целиком"
        if code == 402 and self.model not in self.FREE_MODELS:
            return f"Fish Audio просит оплату: модель {self.model} платная, а на балансе API пусто"
        if code == 402:
            return f"Fish Audio просит оплату: бесплатная модель {self.model} не принята или её лимит закончился"
        if code == 404:
            return "голос с таким ID не найден"
        if code == 429:
            return "слишком много запросов: бесплатный лимит на время закончился"
        if code == 503:
            return "сервер Fish Audio сейчас перегружен"
        return f"ошибка {code}" + (f": {msg}" if msg else "")


# --------------------------------------------------------------------------
# Очередь фраз и воспроизведение
# --------------------------------------------------------------------------

class SoundOut:
    """Один поток вывода звука; закрывается, если долго нечего играть."""

    def __init__(self):
        self.stream = None
        self.sr = None       # частота, которую просили
        self.out_sr = None   # частота, на которой реально открылись динамики

    @staticmethod
    def _open(sr: int):
        import sounddevice as sd
        last = None
        for rate in (sr, 48000, None):
            try:
                if rate is None:
                    rate = int(sd.query_devices(kind="output")["default_samplerate"])
                stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                stream.start()
                return stream, rate
            except Exception as e:  # не все звуковые карты принимают, например, 40 кГц
                last = e
        raise RuntimeError(f"динамики не открылись ({last})")

    def play(self, audio, sr: int, should_stop) -> None:
        if self.stream is None or self.sr != sr:
            self.close()
            self.stream, self.out_sr = self._open(sr)
            self.sr = sr
        data = np.asarray(audio, dtype=np.float32)
        if self.out_sr != sr:
            data = resample(data, sr, self.out_sr)
        block = max(256, int(self.out_sr * 0.05))
        data = data.reshape(-1, 1)
        for i in range(0, len(data), block):
            if should_stop():
                self.abort()
                return
            self.stream.write(data[i:i + block])

    def abort(self) -> None:
        if self.stream is not None:
            try:
                self.stream.abort()
            except Exception:
                pass
        self.close()

    def close(self) -> None:
        if self.stream is not None:
            try:
                self.stream.close()
            except Exception:
                pass
        self.stream = None
        self.sr = self.out_sr = None


class Speaker:
    """Фразы озвучиваются по очереди: пока звучит одна, следующая уже синтезируется."""

    def __init__(self, synth, play=None, on_state=None, gap_s: float = 0.09, idle_close_s: float = 3.0,
                 on_sentence=None):
        self._synth = synth                    # text -> (audio float32, sr)
        self._out = SoundOut() if play is None else None
        self._play = play or self._out.play    # (audio, sr, should_stop) -> None
        self._on_state = on_state or (lambda speaking: None)
        self._on_sentence = on_sentence        # text -> None: фраза вот-вот зазвучит
        self._gap_s = gap_s
        self._idle_close_s = idle_close_s
        self._gen = 0
        self._pending = 0
        self._lock = threading.Lock()
        self._texts: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()

    @property
    def speaking(self) -> bool:
        return self._pending > 0

    def say(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            gen = self._gen
            self._pending += 1
            first = self._pending == 1
        self._texts.put((gen, text))
        if first:
            self._emit(True)

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            was = self._pending > 0
            self._pending = 0
        for q in (self._texts, self._audio):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        if was:
            self._emit(False)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        end = time.monotonic() + timeout
        while self._pending and time.monotonic() < end:
            time.sleep(0.02)
        return not self._pending

    def _emit(self, value: bool) -> None:
        try:
            self._on_state(value)
        except Exception:
            log.exception("speaking callback")

    def _finish_one(self, gen: int) -> None:
        with self._lock:
            if gen != self._gen:
                return
            self._pending = max(0, self._pending - 1)
            idle = self._pending == 0
        if idle:
            self._emit(False)

    def _synth_loop(self) -> None:
        while True:
            gen, text = self._texts.get()
            if gen != self._gen:
                continue
            try:
                audio, sr = self._synth(text)
            except Exception:
                log.exception("synth: %s", text[:80])
                audio, sr = None, 0
            if gen != self._gen:
                continue
            if audio is None or len(audio) == 0:
                self._finish_one(gen)
                continue
            self._audio.put((gen, audio, sr, text))

    def _play_loop(self) -> None:
        while True:
            try:
                gen, audio, sr, text = self._audio.get(timeout=self._idle_close_s)
            except queue.Empty:
                if self._out is not None and not self._pending:
                    self._out.close()  # не держим звуковую карту без дела
                continue
            if gen != self._gen:
                continue
            if self._on_sentence is not None:  # пометки на экране ждут, пока голос дойдёт до своего пункта
                try:
                    self._on_sentence(text)
                except Exception:
                    log.exception("sentence callback")
            if self._gap_s:
                audio = np.concatenate([fade(audio, sr), np.zeros(int(sr * self._gap_s), np.float32)])
            try:
                self._play(audio, sr, lambda: gen != self._gen)
            except Exception:
                log.exception("play")
                if self._out is not None:
                    self._out.abort()
            self._finish_one(gen)


# --------------------------------------------------------------------------
# Всё вместе
# --------------------------------------------------------------------------

VOICE_DEFAULTS = {
    "voice_enabled": True, "voice_reply": "short", "tts_speaker": "aidar", "rvc_model": "",
    "rvc_index": "", "rvc_pitch": 0, "rvc_index_rate": 0.66, "rvc_protect": 0.33,
    "stt_model": "auto", "mic_silence_ms": 2000, "voice_volume": 1.0, "hf_endpoint": "",
    "voice_device": "auto", "tts_engine": "silero", "fish_api_key": "", "fish_voice": "",
    "fish_model": "s3-pro-free", "fish_speed": 1.0, "fish_pitch": 0.0,
}
VOICE_KEYS = tuple(VOICE_DEFAULTS)
FISH_KEYS = ("tts_engine", "fish_api_key", "fish_voice", "fish_model")


def voice_settings(cfg: dict) -> dict:
    out = {}
    for k, default in VOICE_DEFAULTS.items():
        v = cfg.get(k, default)
        out[k] = default if v is None else v
    return out


def _num(value, default, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return default


class VoiceEngine:
    """Голосовая часть целиком. Работает в своём процессе (voicehost.py), загружается в фоне и только то, что понадобилось;
    методы можно звать из любых потоков."""

    def __init__(self, cfg: dict, on_status=None, on_speaking=None, on_sentence=None):
        self.cfg = voice_settings(cfg)
        self.program = str(cfg.get("program") or "illustrator")
        self.on_status = on_status or (lambda status: None)
        self.on_speaking = on_speaking or (lambda speaking: None)
        self.on_sentence = on_sentence or (lambda text: None)
        self.state = "off"        # off, missing, loading, ready, error
        self.note = ""
        self.warning = ""
        self.missing: list[str] = []
        self.tts: SileroTTS | None = None
        self.rvc: RVCConverter | None = None
        self.stt: Transcriber | None = None
        self.stt_note = ""
        self.tts_error = ""
        self.recorder = Recorder()
        self.speaker: Speaker | None = None
        self.fish: FishTTS | None = None
        self.fish_error = ""
        self._fish_pause_until = 0.0
        self._try: tuple | None = None   # проба настроек: (фраза, высота, темп)
        self._loader_lock = threading.Lock()
        self._synth_lock = threading.Lock()
        self._jobs: set[str] = set()
        self._active: set[str] = set()
        self.need: set[str] = {"speak", "listen"}   # что от нас нужно: говорить, разбирать речь

    # ---------------------------------------------------------------- состояние

    def status(self) -> dict:
        speakers = self.tts.speakers if self.tts else list(DEFAULT_SPEAKERS)
        return {
            "state": self.state, "note": self.note, "warning": self.warning,
            "tts_error": self.tts_error,
            "missing": self.missing, "can_speak": self.can_speak(),
            "engine": self.cfg.get("tts_engine") or "silero",
            "fish": self.fish.voice_id if self.fish else "",
            "fish_error": self.fish_error + (". Пока говорит Silero" if self.fish_error and self.tts else ""),
            "fish_model": self.fish.model if self.fish else "",
            "can_listen": self.stt is not None, "stt": self.stt_note,
            "rvc": self.rvc.model_path.name if self.rvc else "",
            "rvc_gpu": bool(self.rvc and self.rvc.on_gpu),
            "speaking": bool(self.speaker and self.speaker.speaking),
            "speakers": speakers, "tts_device": self.tts.device if self.tts else "",
        }

    def _set(self, state: str | None = None, note: str | None = None) -> None:
        if state is not None and (state == "off" or self.cfg.get("voice_enabled", True)):
            self.state = state
        if note is not None:
            self.note = note
        try:
            self.on_status(self.status())
        except Exception:
            log.exception("status callback")

    # ---------------------------------------------------------------- запуск и настройки

    def start(self) -> None:
        if not self.cfg.get("voice_enabled", True):
            self._set("off", "голос выключен в настройках")
            return
        self.missing = missing_packages(("all", "stt", "tts"))
        if self.missing:
            self._set("missing", "голос не установлен: запусти install_voice.bat")
            return
        jobs = self._parts(self.need)
        if jobs:
            self._schedule(jobs)
        else:                                       # пока ничего не просили: ждём
            self._set("ready", "")

    def _parts(self, need) -> set[str]:
        """Что загрузить, чтобы говорить (speak) и разбирать речь (listen). Диктор Silero рядом с Fish Audio только запасной:
        его загружаем, если Fish Audio не ответит."""
        out = set()
        if "speak" in need:
            out |= {"fish"} if self.cfg.get("tts_engine") == "fish" else {"tts", "rvc"}
        if "listen" in need:
            out.add("stt")
        return out

    def prepare(self, what: str) -> None:
        """Понадобилось ещё и это. Загруженное и то, что уже загружается, не трогаем."""
        self.need.add(what)
        if self.state in ("off", "missing"):
            return
        ready = {"tts": self.tts, "rvc": self.tts, "stt": self.stt, "fish": self.fish}
        jobs = {j for j in self._parts({what}) if ready[j] is None} - self._jobs - self._active
        if jobs:
            self._schedule(jobs)

    def apply(self, cfg: dict) -> None:
        self.program = str(cfg.get("program") or "illustrator")
        new = voice_settings(cfg)
        old, self.cfg = self.cfg, new
        if not new.get("voice_enabled", True):
            self.stop_speaking()
            self._set("off", "голос выключен в настройках")
            return
        if self.state in ("off", "missing", "error") and not (self.tts or self.fish or self.stt):
            self.start()
            return
        if self.state == "off":  # голос снова включили, модели уже загружены
            self.state = "ready"
        jobs = set()
        if self.tts and new.get("tts_speaker") != old.get("tts_speaker"):
            self.tts.set_speaker(new.get("tts_speaker") or "aidar")
        if self.fish:
            self.fish.speed, self.fish.pitch = new.get("fish_speed"), new.get("fish_pitch")
        busy = self._jobs | self._active
        if "speak" in self.need:
            if any(new.get(k) != old.get(k) for k in FISH_KEYS):
                jobs.add("fish")
            if self.tts and any(new.get(k) != old.get(k) for k in ("rvc_model", "rvc_index", "voice_device")):
                jobs.add("rvc")
            elif self.rvc and any(new.get(k) != old.get(k) for k in ("rvc_pitch", "rvc_index_rate", "rvc_protect")):
                jobs.add("rvc_conf")
            if new.get("tts_engine") != "fish" and self.tts is None and "tts" not in busy:
                jobs |= {"tts", "rvc"}
        if "listen" in self.need and (new.get("stt_model") != old.get("stt_model") or (self.stt is None and "stt" not in busy)):
            jobs.add("stt")
        if jobs:
            self._schedule(jobs)
        else:
            self._set()

    def _schedule(self, jobs: set[str]) -> None:
        self._jobs |= jobs
        threading.Thread(target=self._run_jobs, daemon=True, name="voice-load").start()

    def _run_jobs(self) -> None:
        with self._loader_lock:
            jobs = set(self._jobs)
            if not jobs:
                return
            self._active = jobs                      # и только потом убираем из очереди: иначе на миг казалось бы, что всё готово
            self._jobs.difference_update(jobs)
            try:
                self._do_jobs(jobs)
            except Exception as e:  # чтобы состояние не зависло в «загружается»
                log.exception("voice jobs")
                self._set("ready" if (self.tts or self.fish or self.stt) else "error", f"сбой загрузки голоса: {e}")
            finally:
                self._active = set()
                self._set()

    def _do_jobs(self, jobs: set[str]) -> None:
        prepare_environment(str(self.cfg.get("hf_endpoint") or ""))
        device = "cpu" if self.cfg.get("voice_device") == "cpu" else "auto"
        if "tts" in jobs or (self.tts is None and "rvc" in jobs):
            self._load_tts(device)
        if self.tts is not None:
            if "rvc" in jobs or ("tts" in jobs and self.cfg.get("rvc_model") and self.rvc is None):
                self._load_rvc(device)
            elif "rvc_conf" in jobs and self.rvc:
                try:
                    self.rvc.configure(_num(self.cfg.get("rvc_pitch"), 0, int),
                                       _num(self.cfg.get("rvc_index_rate"), 0.66),
                                       _num(self.cfg.get("rvc_protect"), 0.33))
                except Exception as e:
                    log.exception("rvc configure")
                    self.warning = f"настройки голоса не применились: {e}"
        if "fish" in jobs:
            self._load_fish()
            if self.fish_error:
                self._load_spare(device)
        self._set("ready" if self.tts or self.fish or self.stt else "loading", "")
        if "stt" in jobs:
            self._load_stt()
        if self.tts is None and self.fish is None and self.stt is None:
            self._set("error", self.tts_error or self.fish_error or self.stt_note or "голос не загрузился")

    def _ensure_speaker(self) -> None:
        if self.speaker is None:
            self.speaker = Speaker(self._synth, on_state=self._speaking_changed, on_sentence=self._sentence_started)

    def _load_tts(self, device: str) -> None:
        self._set("loading", "загружаю голос…")
        try:
            tts = SileroTTS(str(self.cfg.get("tts_speaker") or "aidar"), device)
            tts.load(lambda n: self._set(None, n))
            self.tts, self.tts_error = tts, ""
            self._ensure_speaker()
        except Exception as e:
            log.exception("tts load")
            self.tts_error = f"озвучка не загрузилась: {e}"

    def _load_spare(self, device: str) -> None:
        """Fish Audio не отвечает: загрузить запасной голос на компьютере."""
        if self.tts is None:
            self._load_tts(device)
            if self.tts is not None and self.cfg.get("rvc_model"):
                self._load_rvc(device)

    def _load_fish(self) -> None:
        self.fish_error = ""
        self._fish_pause_until = 0.0
        if self.cfg.get("tts_engine") != "fish":
            self.fish = None
            return
        self._set("loading", "подключаюсь к Fish Audio…")
        try:
            fish = FishTTS(str(self.cfg.get("fish_api_key") or ""), str(self.cfg.get("fish_voice") or ""),
                           str(self.cfg.get("fish_model") or "s3-pro-free"), self.cfg.get("fish_speed"),
                           pitch=self.cfg.get("fish_pitch"))
            fish.load(lambda n: self._set(None, n))
            self.fish = fish
            self._ensure_speaker()
        except Exception as e:
            log.warning("fish load: %s", e)
            self.fish = None
            self.fish_error = f"Fish Audio: {e}"

    def _load_rvc(self, device: str) -> None:
        name = str(self.cfg.get("rvc_model") or "")
        path = voice_path(name)
        self.warning = ""
        if not name:
            with self._synth_lock:
                self.rvc = None
            return
        if path is None:
            with self._synth_lock:
                self.rvc = None
            self.warning = f"не найден файл модели голоса {name}, пока звучит обычный диктор"
            return
        if missing_packages(("rvc",)):
            with self._synth_lock:
                self.rvc = None
            self.warning = "для своего голоса не хватает библиотек: запусти install_voice.bat ещё раз"
            return
        self._set("loading", f"загружаю голос {path.stem}…")
        try:
            conv = RVCConverter(path, voice_path(str(self.cfg.get("rvc_index") or "")),
                                _num(self.cfg.get("rvc_pitch"), 0, int),
                                _num(self.cfg.get("rvc_index_rate"), 0.66),
                                _num(self.cfg.get("rvc_protect"), 0.33), device)
            conv.load(lambda n: self._set(None, n))
        except Exception as e:
            log.exception("rvc load")
            self.warning = f"модель голоса не загрузилась ({e}), пока звучит обычный диктор"
            conv = None
        if conv is not None and getattr(conv, "note", ""):
            self.warning = conv.note
        with self._synth_lock:
            self.rvc = conv
        self._free_gpu_cache()

    def _load_stt(self) -> None:
        self.stt_note = "загружается…"
        self._set()
        try:
            stt = Transcriber(str(self.cfg.get("stt_model") or "auto"))
            desc = stt.load(lambda n: self._set(None, n))
            self.stt, self.stt_note = stt, desc
        except Exception as e:
            log.exception("stt load")
            self.stt, self.stt_note = None, f"ошибка: {e}"
        self._set("ready" if (self.tts or self.fish or self.stt) else "error", "")

    @staticmethod
    def _free_gpu_cache() -> None:
        try:
            import gc

            import torch
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def loading(self) -> bool:
        return bool(self._jobs or self._active)

    # ---------------------------------------------------------------- речь

    def _speaking_changed(self, value: bool) -> None:
        try:
            self.on_speaking(value)
        except Exception:
            log.exception("speaking callback")

    def _sentence_started(self, text: str) -> None:
        try:
            self.on_sentence(text)
        except Exception:
            log.exception("sentence callback")

    def _voice_reloading(self) -> bool:
        return not {"tts", "fish", "rvc", "rvc_conf"}.isdisjoint(self._jobs | self._active)

    def _synth(self, text: str):
        # Не отправлять новую фразу через предыдущий голос, пока загружается выбранный.
        if self._voice_reloading():
            return None, 0
        audio, sr = None, 0
        fish = self.fish if self.cfg.get("tts_engine") == "fish" else None
        trying = self._try
        if fish is not None and trying and trying[0] == text:
            self._try = None
            try:
                audio, sr = fish.sample(*trying), fish.SR
                self.fish_error, self._fish_pause_until = "", 0.0
            except Exception as e:  # запасным голосом пробу не говорим: настраивают не его
                log.warning("fish sample: %s", e)
                self.fish_error = f"Fish Audio: {e}"
            self._set()
            return audio, sr
        if fish is not None and time.monotonic() >= self._fish_pause_until:
            try:
                audio, sr = fish.synth(text), fish.SR
                if self.fish_error:
                    self.fish_error = ""
                    self._set()
            except Exception as e:
                log.warning("fish synth: %s", e)
                self._fish_pause_until = time.monotonic() + 60  # минуту не дёргаем сервер
                self.fish_error = f"Fish Audio: {e}"
                self._set()
        if audio is None:
            if self.tts is None:
                with self._loader_lock:
                    self._load_spare("cpu" if self.cfg.get("voice_device") == "cpu" else "auto")
                    self._set("ready", "")
            with self._synth_lock:
                tts, rvc = self.tts, self.rvc
                if tts is None:
                    return None, 0
                audio, sr = tts.synth(text), tts.SR
                if rvc is not None:
                    try:
                        audio, sr = rvc.convert(audio, sr)
                    except Exception:
                        log.exception("rvc convert")  # эту фразу скажем обычным голосом
        vol = _num(self.cfg.get("voice_volume"), 1.0)
        if vol != 1.0:
            audio = np.clip(audio * vol, -1.0, 1.0)
        return audio, sr

    def can_speak(self) -> bool:
        return (self.state != "off" and bool(self.tts or self.fish) and self.speaker is not None
                and not self._voice_reloading())

    def say(self, text: str) -> None:
        if self.can_speak():
            self.speaker.say(text)

    def try_fish(self, text: str, pitch: float, speed: float) -> bool:
        """Сказать пробную фразу голосом Fish Audio с этой высотой и темпом, ничего не сохраняя."""
        if self.fish is None or self.cfg.get("tts_engine") != "fish" or not self.can_speak():
            return False
        self.stop_speaking()
        self._try = (text, pitch, speed)
        self.speaker.say(text)
        return True

    def stop_speaking(self) -> None:
        if self.speaker:
            self.speaker.stop()

    @property
    def speaking(self) -> bool:
        return bool(self.speaker and self.speaker.speaking)

    # ---------------------------------------------------------------- микрофон

    def can_listen(self) -> bool:
        return self.stt is not None

    def record(self, stop_event: threading.Event):
        silence = _num(self.cfg.get("mic_silence_ms"), 2000, int)
        return self.recorder.record(stop_event, silence_ms=max(400, min(silence, 5000)))

    def transcribe(self, audio) -> str:
        if self.stt is None:
            raise RuntimeError("распознавание речи ещё не загрузилось")
        return self.stt.transcribe(audio, WHISPER_PROMPTS.get(self.program, WHISPER_PROMPT))


if __name__ == "__main__":  # служебный режим: проверка Whisper на видеокарте
    if len(sys.argv) >= 4 and sys.argv[1] == "--probe-whisper":
        sys.exit(_probe_main(sys.argv[2], sys.argv[3]))
    print("Этот файл запускается из репетитора. Проверка голоса: voice_check.py")
