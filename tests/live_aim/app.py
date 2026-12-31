"""Сам Репетитор, только окно пометок видно на снимке экрана: иначе измерить нечего."""
import os, sys
root = sys.argv[1]; os.chdir(root); sys.path.insert(0, root); sys.argv[:] = [os.path.join(root, "tutor.py")]  # страницу окно ищет рядом с программой
import overlay
overlay.user32.SetWindowDisplayAffinity = lambda *a: 0
import tutor
if tutor.IMPORT_ERROR: print(tutor.IMPORT_ERROR, flush=True); sys.exit(1)
tutor.main()
