"""Ролик-превью живых пометок: поверх снимка Illustrator и в чате.

Кадры поверх экрана собирает тот же движок, что и в программе (overlay.MarksAnimation),
только время идёт по кадрам ролика. Чат записывается в Chromium.
Запуск: python tests/preview_live.py  ->  tests/out/live_preview.mp4
"""
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import overlay as ov  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
W, H, FPS = 1280, 800, 30
SHOT = Path("/mnt/user-data/uploads/80d7540e-image.png")   # снимок экрана с Illustrator
FONT_DIR = Path("/usr/share/fonts/opentype/inter")


def font(size, weight="Regular"):
    for p in (FONT_DIR / f"Inter-{weight}.otf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")):
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def backdrop() -> Image.Image:
    if SHOT.exists():
        im = Image.open(SHOT).convert("RGB")
        return im.crop((0, 150, 1760, 1250)).resize((W, H), Image.LANCZOS).convert("RGBA")
    im = Image.new("RGBA", (W, H), (83, 83, 83, 255))      # без снимка: простой макет
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 80, H), fill=(50, 50, 50, 255))
    d.rectangle((160, 20, 1040, H - 20), fill=(255, 240, 244, 255))
    return im


def badge(n, x, y, color):
    return (f'<circle cx="{x}" cy="{y}" r="16" fill="{color}"/>'
            f'<text x="{x}" y="{y + 6}" font-size="18" font-weight="bold" fill="#fff" text-anchor="middle">{n}</text>')


def label(text, x, y, color):
    return (f'<text x="{x}" y="{y}" font-size="24" fill="{color}" stroke="#ffffff" stroke-width="6" '
            f'paint-order="stroke">{text}</text>')


G, P, B = "#22c55e", "#ff3b6b", "#3b82f6"
REVIEW = (f'<g data-n="1"><circle cx="472" cy="468" r="52" fill="none" stroke="{G}" stroke-width="4"/>'
          f'{badge(1, 522, 522, G)}{label("живой взгляд", 250, 478, G)}</g>'
          f'<g data-n="2"><rect x="262" y="18" width="300" height="175" rx="10" fill="none" stroke="{P}" stroke-width="4"/>'
          f'<path d="M 645 108 L 584 95" stroke="{P}" stroke-width="4" fill="none"/>'
          f'<path d="M 568 92 L 585.3 87.5 L 582.1 103.1 Z" fill="{P}"/>'
          f'{badge(2, 582, 30, P)}{label("корона наклонена", 652, 116, P)}</g>'
          f'<g data-n="3"><line x1="724" y1="290" x2="698" y2="660" stroke="{B}" stroke-width="3" stroke-dasharray="10 6"/>'
          f'{badge(3, 745, 282, B)}{label("ось лица", 768, 290, B)}</g>')
STEP = f'<rect x="40" y="344" width="34" height="33" rx="4" fill="none" stroke="{P}" stroke-width="3"/>'
SCREEN = (0, 0, W, H)


def caption(img, title, line, small=False):
    d = ImageDraw.Draw(img)
    f1, f2 = font(18, "Medium"), font(24 if not small else 22, "SemiBold")
    w = max(d.textlength(title, font=f1), d.textlength(line, font=f2)) + 56
    x0, y0 = (W - w) / 2, H - 92
    bar = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(bar).rounded_rectangle((x0, y0, x0 + w, y0 + 76), radius=18, fill=(20, 16, 24, 205))
    img.alpha_composite(bar)
    d.text((W / 2, y0 + 22), title, font=f1, fill=(255, 205, 220, 255), anchor="mm")
    d.text((W / 2, y0 + 52), line, font=f2, fill=(255, 255, 255, 255), anchor="mm")


def overlay_scene(bg, marks, title, line, seconds, step=False, holds=(), voice=(), still=0.5):
    """Кадры одной сцены. voice: [(время, фраза, номера)] — что говорит голос и что этим отпускает."""
    an = ov.plan_marks(marks, W, H, SCREEN, step=step)
    if holds:
        an.hold(holds)
    frames = []
    last = None
    n = int((still + seconds) * FPS)
    for i in range(n):
        t = i / FPS - still
        img = bg.copy()
        say = line
        if t >= 0:
            if an.t0 is None:
                an.start(0.0)
            for vt, text, nums in voice:
                if t >= vt:
                    say = f"Голос: «{text}»"
                    if nums and an.held & set(nums):
                        an.release(nums, vt)
            if voice and t >= voice[-1][0] + 2.6:
                an.release_all(t)
                say = line
            fr = an.frame(t)
            last = fr if fr is not None else last
            if last is not None:
                img.alpha_composite(last, (an.x, an.y))
        caption(img, title, say, small=bool(voice))
        frames.append(img)
    return frames


def chat_scene(bg, title, line, seconds=5.2):
    """Тот же ответ в чате: запись Chromium, потом кадры на фоне."""
    from playwright.sync_api import sync_playwright
    ui = Path(tempfile.gettempdir()) / "rep_ui_live_prev"
    shutil.rmtree(ui, ignore_errors=True)
    shutil.copytree(SRC / "ui", ui)
    bg.convert("RGB").save(ui / "shot.png")
    vid = Path(tempfile.mkdtemp())
    fig = (f'<p><b>Как тебе?</b> Три места, по номерам на картинке:</p><figure class="annot" data-screen="k1">'
           f'<svg viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid meet"><image href="shot.png" x="0" y="0" '
           f'width="{W}" height="{H}"/><g class="marks">{REVIEW}</g></svg></figure>'
           f'<ol><li>Взгляд живой, глаза хорошо читаются.</li><li>Корона чуть наклонена: выровняй её по оси.</li>'
           f'<li>Нос и рот держи на одной оси лица.</li></ol>')
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 480, "height": 800}, record_video_dir=str(vid),
                            record_video_size={"width": 480, "height": 800})
        t_start = time.monotonic()
        pg = ctx.new_page()
        pg.goto((ui / "index.html").as_uri())
        pg.evaluate("""window.pywebview = {api: {show_marks: async k => ({ok: true, seconds: 30}), hide_marks: async () => true}};
                       S.info.marks_animation = 'live';""")
        pg.evaluate("app.addUser('Оцени мою работу', []); app.startAi();")
        pg.wait_for_timeout(600)
        t_done = time.monotonic() - t_start
        pg.evaluate("h => app.onDone(h, '')", fig)
        pg.wait_for_timeout(int(seconds * 1000) + 300)
        ctx.close()
        b.close()
    webm = next(vid.glob("*.webm"))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t_done - 0.4):.2f}", "-i", str(webm),
                          "-t", f"{seconds:.2f}", "-r", str(FPS), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    size = 480 * 800 * 3
    back = bg.filter(ImageFilter.GaussianBlur(6))
    back = Image.alpha_composite(back, Image.new("RGBA", back.size, (10, 8, 14, 150)))
    frames = []
    for k in range(len(raw) // size):
        shot = Image.frombytes("RGB", (480, 800), raw[k * size:(k + 1) * size]).convert("RGBA")
        img = back.copy()
        img.alpha_composite(shot.resize((432, 720), Image.LANCZOS), ((W - 432) // 2, 0))
        caption(img, title, line)
        frames.append(img)
    shutil.rmtree(vid, ignore_errors=True)
    return frames


def main():
    bg = backdrop()
    scenes = [
        overlay_scene(bg, REVIEW, "1. Живые пометки", "По номерам: линии рисуются, номера выскакивают, пунктир бежит", 5.2),
        overlay_scene(bg, STEP, "2. Пошаговый показ", "Цель прорисовывается, вокруг расходятся волны", 3.6, step=True),
        overlay_scene(bg, REVIEW, "3. Вместе с голосом", "Каждый пункт появляется, когда голос до него доходит", 9.4,
                      holds={2, 3}, voice=[(0.0, "Первое: взгляд получился живой.", [1]),
                                           (2.6, "Второе: корона чуть наклонена.", [2]),
                                           (5.2, "Третье: нос и рот на одной оси.", [3])]),
        chat_scene(bg, "4. В чате", "Пометки на снимке в ответе появляются так же"),
    ]
    out = OUT / "live_preview.mp4"
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], stdin=subprocess.PIPE)
    count = 0
    for frames in scenes:
        for img in frames:
            enc.stdin.write(img.convert("RGB").tobytes())
            count += 1
    enc.stdin.close()
    enc.wait()
    print(out, count, "frames", round(count / FPS, 1), "s")
    # кадры для быстрого просмотра
    sheet = Image.new("RGB", (640 * 4, 400 * 3))
    picks = [(0, 20), (0, 40), (0, 70), (0, 160), (1, 20), (1, 45), (1, 75), (2, 40), (2, 110), (2, 190),
             (3, 30), (3, 140)]
    for k, (s, f) in enumerate(picks):
        fr = scenes[s][min(f, len(scenes[s]) - 1)].convert("RGB").resize((640, 400), Image.LANCZOS)
        sheet.paste(fr, ((k % 4) * 640, (k // 4) * 400))
    sheet.save(OUT / "live_preview_sheet.png")


if __name__ == "__main__":
    main()
