"""Выбор места на экране (picker.py): что считается областью, щелчок, двойной щелчок, края экранов, подсказка."""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import picker  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


ALL = (-1920, -1084, 2560, 1600)               # три монитора, как у Дианы
d = picker.Drag(ALL)
check("not pressed yet: nothing is chosen", d.rect(100, 100) is None)
d.press(300, 400)
check("a tiny movement is not a region", d.rect(305, 500) is None and d.rect(300, 400) is None)
check("a region in any direction", d.rect(500, 450) == (300, 400, 500, 450) and d.rect(100, 300) == (100, 300, 300, 400))
check("on another monitor too", d.rect(-1500, -900) == (-1500, -900, 300, 400))
check("not further than the screens", d.rect(9000, 9000) == (300, 400, 2560, 1600))
check("released: this is the choice", d.release(500, 450, 10.0) == (300, 400, 500, 450) and d.start is None)
d.press(10, 10)
check("a click is not a choice", d.release(11, 11, 20.0) is None)
d.press(10, 10)
check("the second one right after it: the whole screen", d.release(10, 12, 20.3) == picker.WHOLE == ())
d.press(10, 10)
d.release(10, 10, 30.0)
d.press(10, 10)
check("two slow clicks are two clicks", d.release(10, 10, 31.0) is None)
one, two = picker.hint_image("Выдели мышкой", 1.0), picker.hint_image("Выдели мышкой", 1.5)
check("the hint grows with the scale of the screen", 1.35 < two.width / one.width < 1.65 and one.getpixel((one.width // 2, 3))[3] > 200 and one.getpixel((0, 0))[3] == 0)
if not picker.overlay.IS_WINDOWS:
    check("not Windows: nothing to choose with", picker.Picker().pick("?") is None and not picker.Picker().available)

print("\nfails:", fails)
sys.exit(1 if fails else 0)
