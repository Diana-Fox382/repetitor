"""Окно с мишенями на указанном мониторе. dpi: 0 не знает о масштабе (Windows растягивает его сама), 1 знает общий, 2 у каждого экрана свой."""
import ctypes, sys
dpi, x, y, w, h, mode, title = int(sys.argv[1]), *map(int, sys.argv[2:6]), sys.argv[6], sys.argv[7]
ctypes.windll.shcore.SetProcessDpiAwareness(dpi)
import tkinter as tk
r = tk.Tk(); r.title(title); r.geometry(f"{w}x{h}+{x}+{y}")
c = tk.Canvas(r, bg="#f4f4f4", highlightthickness=0); c.pack(fill="both", expand=True)
def paint(e=None):
    c.delete("all"); W, H = c.winfo_width(), c.winfo_height()
    for i in range(0, W, 40): c.create_line(i, 0, i, H, fill="#e2e2e2")
    for fx, fy in ((.06, .08), (.5, .1), (.94, .07), (.3, .45), (.72, .5), (.07, .93), (.55, .9), (.95, .94)):
        X, Y = W * fx, H * fy; c.create_rectangle(X - 5, Y - 5, X + 5, Y + 5, fill="#ff00ff", outline="")
c.bind("<Configure>", paint)
def go():
    if mode == "max": r.state("zoomed")
    r.lift(); r.focus_force()
r.after(700, go); r.mainloop()
