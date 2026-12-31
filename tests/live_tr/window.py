"""Чужая программа с обычным английским интерфейсом: меню, заголовок, абзац, кнопки, тёмная панель, список. Пишет в файл, что с ней делали."""
import ctypes, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import tkinter as tk
x, y, w, h = map(int, sys.argv[1:5]); k, title, path = float(sys.argv[5]), sys.argv[6], sys.argv[7]
r = tk.Tk(); r.title(title); r.geometry(f"{w}x{h}+{x}+{y}")
c = tk.Canvas(r, bg="#f6f6f8", highlightthickness=0); c.pack(fill="both", expand=True)
def say(*a):
    with open(path, "a", encoding="utf-8") as f: print(*a, file=f)
def text(px, py, s, size=14, color="#202124", bold=False, **o):
    return c.create_text(px * k, py * k, text=s, fill=color, anchor="nw", font=("Segoe UI", -round(size * k), "bold" if bold else "normal"), **o)
c.create_rectangle(0, 0, w, 30 * k, fill="#ffffff", outline="")
px = 14
for s in ("File", "Edit", "Image", "Layer", "Select", "Filter", "View", "Window", "Help"):
    i = text(px, 6, s, 13); b = c.bbox(i); px = b[2] / k + 18
text(24, 48, "Export your artwork", 24, bold=True)
text(24, 92, "Choose a format and a folder for your picture. Transparent areas stay transparent only in PNG files, all other formats fill them with white.", 14, "#4a4d55", width=430 * k)
for n, s in enumerate(("Embed color profile", "Include hidden layers", "Open the folder after export")):
    c.create_rectangle(26 * k, (172 + n * 28) * k, 40 * k, (186 + n * 28) * k, outline="#80868b", fill="#ffffff"); text(50, 169 + n * 28, s)
def button(px, py, bw, s, fill, color, tag):
    c.create_rectangle(px * k, py * k, (px + bw) * k, (py + 34) * k, fill=fill, outline="#c8ccd2", tags=tag)
    i = c.create_text((px + bw / 2) * k, (py + 17) * k, text=s, fill=color, font=("Segoe UI", -round(14 * k), "bold"), tags=tag)
    c.tag_bind(tag, "<Button-1>", lambda e: say("щелчок", s))
button(24, 268, 130, "Save a copy", "#6a4bd8", "#ffffff", "save"); button(166, 268, 100, "Cancel", "#ffffff", "#202124", "cancel")
c.create_rectangle(480 * k, 30 * k, w, h, fill="#26272b", outline="")
text(496, 42, "Layers", 15, "#ffffff", True)
for n, s in enumerate(("Background", "Shadow under the cat", "Outline", "Text layer")):
    c.create_rectangle(490 * k, (70 + n * 34) * k, w - 10 * k, (100 + n * 34) * k, fill="#35373d" if n else "#4b3f8f", outline=""); text(502, 76 + n * 34, s, 13, "#e8eaed")
text(496, 216, "Opacity: 75%", 13, "#b9bdc6")
for n in range(40): text(24, 330 + n * 24, f"Recent file number {n + 1}", 13, "#5f6368")
c.configure(scrollregion=(0, 0, w, 1320 * k))
c.bind_all("<MouseWheel>", lambda e: (c.yview_scroll(-1 if e.delta > 0 else 1, "pages"), say("колесо")))
r.bind_all("<Key>", lambda e: say("клавиша", e.keysym))
m = tk.Menu(r, tearoff=0)
for s in ("New window", "Open recent", "Close without saving", "Print the page", "Preferences", "Quit"): m.add_command(label=s, command=lambda s=s: say("меню", s))
c.bind("<Button-3>", lambda e: (say("правая кнопка"), m.tk_popup(e.x_root, e.y_root)))
r.after(500, lambda: (r.lift(), r.focus_force())); r.mainloop()
