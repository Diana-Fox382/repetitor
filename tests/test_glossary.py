"""Словарик и новеллы переводчика (glossary.py): слова-исключения, имена, правки человека, контекст, правила для модели."""
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import glossary as G  # noqa: E402

WORK = Path(tempfile.gettempdir()) / "rep_glossary_test"
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir()
PATH = WORK / "glossary.json"
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


W = G.Word
# ---------------------------------------------------------------- найти слово в тексте
yes = [("Молочко", "Молочка нигде не было."), ("Молочко", "— Молочком? — спросил он"), ("Молочко", "МОЛОЧКУ понравилось"), ("Unity", "Open it in Unity's editor"),
       ("Unity", "unity / hub"), ("Лес Теней", "в Лесу Теней"), ("Лес Теней", "в Лесу / Теней"), ("Kaede", "Kaede!"), ("楓", "楓さんは"), ("Shape Builder", "shape / builder tool"), ("C++", "код на C++"), ("Кот", "Кота нет")]
no = [("Молочко", "Молоко убежало"), ("Unity", "community center"), ("Unity", "unit"), ("Кот", "Который час?"), ("Kaede", "Kaedeharu"), ("Лес", "Олеся"), ("", "что угодно")]
check("a word is found in any form, on any line, in any case", all(G.occurs(*x) for x in yes), [x for x in yes if not G.occurs(*x)])
check("a part of another word is not that word", not any(G.occurs(*x) for x in no), [x for x in no if G.occurs(*x)])

# ---------------------------------------------------------------- книжки и слова
g = G.Glossary(PATH)
check("empty at first: only the common book", [b["id"] for b in g.books()] == [G.COMMON] and g.words(None, "ru") == [] and not PATH.exists())
g.put(G.COMMON, "  Unity ", "", "программа")
g.put(G.COMMON, "Save", "Сохранить", lang="ru")
n = g.add("  Лес   Теней ")
check("the same novel is not made twice", g.add("лес теней") == n and [b["name"] for b in g.books()] == ["", "Лес Теней"])
g.put(n, "Молочко", "Molochko", "кошка, она", lang="en")
g.put(n, "unity", "Единство", "орден", lang="ru")
check("the common words work everywhere", [(w.source, w.target) for w in g.words(None, "ru")] == [("Unity", ""), ("Save", "Сохранить")])
check("in a novel its own meaning wins", {w.source: w.target for w in g.words(n, "ru")} == {"unity": "Единство", "Save": "Сохранить", "Molochko": "Молочко"}, g.words(n, "ru"))
check("a translation into one language is not used for another, exceptions are", {w.source: w.target for w in g.words(n, "de")} == {"Unity": ""}, g.words(n, "de"))
check("a name works both ways", [w.target for w in g.words(n, "en") if w.source == "Молочко"] == ["Molochko"] and [w.target for w in g.words(n, "ru") if w.source == "Molochko"] == ["Молочко"])
g.put(n, "Milk", "Молочко", "кошка, она")
check("written in a talk, for no language in particular: works for the one it looks like, and back", {w.source: w.target for w in g.words(n, "ru")}.get("Milk") == "Молочко"
      and {w.source: w.target for w in g.words(n, "en")}["Молочко"] == "Milk" and "Milk" not in {w.source for w in g.words(n, "en")} and g.words(n, None)[-1].target == "Молочко")
g.remove(n, "Milk")
check("a language is written down only if the word looks like it", (G.language_of("Molochko", "en"), G.language_of("Molochko", "ru"), G.language_of("Каэдэ", "ru"), G.language_of("", "ru")) == ("en", "", "ru", ""))
check("found by the model does not replace what she wrote, nor repeats the common book", g.put(n, "МОЛОЧКО", "Milk", by=G.FOUND, lang="en") is None and g.put(n, "Save", "Спасти", by=G.FOUND) is None
      and g.put(n, "Kaede", "Каэдэ", "одноклассница", by=G.FOUND, lang="ru")["by"] == G.FOUND)
check("she corrects a found one: now it is hers", g.put(n, "Kaede", "Каэде", "она", lang="ru", old="Kaede")["by"] == G.ME and g.put(n, "Kaede", "Каэдэ", by=G.FOUND, lang="ru") is None
      and [w["target"] for w in g.book(n)["words"] if w["source"] == "Kaede"] == ["Каэде"])
g.put(n, "Ren", "Рен", lang="ru")
check("a word is renamed in its place, without a twin", g.put(n, "Kaede", "Каэде", old="Ren", lang="ru") and [w["source"] for w in g.book(n)["words"]].count("Kaede") == 1 and "Ren" not in [w["source"] for w in g.book(n)["words"]])
check("the same as the original means «do not translate»", g.put(G.COMMON, "Blender", "blender")["target"] == "")
check("nothing to write down: refused", g.put(n, "  ", "x") is None and g.put("nope", "a", "b") is None)
check("removed", g.remove(G.COMMON, "BLENDER") and not g.remove(G.COMMON, "Blender") and not g.remove("nope", "x"))
g.edit(n, about="Сказка.\nВсе на «ты».", learn=False)
again = G.Glossary(PATH)
check("everything is kept on the disk", again.book(n)["about"] == "Сказка.\nВсе на «ты»." and again.book(n)["learn"] is False and {w["source"] for w in again.book(n)["words"]} == {"Молочко", "unity", "Kaede"}
      and again.words(None, "ru") == g.words(None, "ru"))
check("the common book cannot be deleted or renamed", not g.drop(G.COMMON) and not g.edit(G.COMMON, name="x"))
PATH.write_text("{ не json", "utf-8")
b = G.Glossary(PATH)
check("a broken file is put aside, the work goes on", b.words(None, "ru") == [] and (WORK / "glossary.broken.json").exists() and b.put(G.COMMON, "Unity"))
PATH.write_text(json.dumps({"books": [{"id": "n1", "name": 5, "words": [{"source": "A"}, {"source": "a"}, {"x": 1}, "мусор", {"source": "Б", "target": "B" * 999}], "tail": [["a"], ["b", "c"], 7]}, 3]}), "utf-8")
b = G.Glossary(PATH)
check("odd contents are cleaned, nothing falls", [w["source"] for w in b.book("n1")["words"]] == ["A", "Б"] and len(b.book("n1")["words"][1]["target"]) == G.WORD and b.book("n1")["tail"] == 1 and b.has(G.COMMON))

# ---------------------------------------------------------------- правила для модели и проверка перевода
words = [W("Unity", "", "программа"), W("Молочко", "Molochko", "кошка, она"), W("Cancel", "Отменить", by=G.FOUND)]
check("rules are plain lines", G.rules(words) == "- Unity: не переводить (программа)\n- Молочко → Molochko (кошка, она)\n- Cancel → Отменить", G.rules(words))
check("in a talk about several languages it is said which one the word is for", G.rules([W("Молочко", "Molochko", "кошка", lang="en"), W("A", "", lang="en")], {"en": "английский"}) == "- Молочко → Molochko (на английский; кошка)\n- A: не переводить")
check("only words from the text go, or the most important ones", G.among(words, "Open Unity") == words[:1] and G.among(words, None)[0].by == G.ME and len(G.among([W(str(i)) for i in range(300)], None)) == G.SHOWN_MOST)
bad = lambda a, z: [w.source for w in G.broken(a, z, words)]
check("the rules are kept: nothing to say", not bad("Open Unity", "Открой Unity") and not bad("Молочко пришла", "Molochko's here") and not bad("Cancel", "ОТМЕНИТЬ") and not bad("Close", "Закрыть"))
check("the rules are broken: it is seen", bad("Open Unity", "Открой Единство") == ["Unity"] and bad("Где Молочко?", "Where is Milk?") == ["Молочко"] and bad("Cancel", "Отмена") == ["Cancel"])
name = [W("Kaede", "", "имя девушки")]
same = [("Kaede", "Kaede smiled", "Каэдэ улыбнулась"), ("Молочко", "Молочко ушла", "Molochko left"), ("Elizabeth", "Dear Elizabeth", "Дорогая Элизабет"), ("Ren", "I met Ren", "Пришла с Реном"),
        ("Лес Теней", "в Лесу Теней", "in Les Teney"), ("楓", "楓さん", "Каэдэ"), ("Джек", "Привет, Джек", "Hi, Jack"), ("Unity", "Open Unity", "Открой Юнити")]
other = [("Молочко", "Молочко ушла", "Milk left"), ("Unity", "Open Unity", "Открой Единство"), ("Рассвет", "Отряд «Рассвет»", "The Dawn Squad")]
check("a name written in other letters is not a mistake", not [x for x in same if G.broken(x[1], x[2], [W(x[0])])], [x for x in same if G.broken(x[1], x[2], [W(x[0])])])
check("a name that was translated is", all(G.broken(x[1], x[2], [W(x[0])]) for x in other), [x for x in other if not G.broken(x[1], x[2], [W(x[0])])])

# ---------------------------------------------------------------- строчки «запиши» от модели
check("a line for the book: she asked, or the model found a name", G.new_word("[+] Kaede = Каэдэ | одноклассница, она") == ("Kaede", "Каэдэ", "одноклассница, она", G.ME)
      and G.new_word("- [*] «Лес Теней» → Shadow Wood") == ("Лес Теней", "Shadow Wood", "", G.FOUND))
check("«do not translate» in any wording", all(G.new_word(f"[+] Unity = {x}") == ("Unity", "", "", G.ME) for x in ("", "=", "Unity", "не переводить")) and G.new_word("[+] Unity = | программа") == ("Unity", "", "программа", G.ME))
check("ordinary lines are left alone", all(G.new_word(x) is None for x in ("[7] Save = Сохранить", "a = b", "[+] без перевода", "[+] = x", "")))
text, new = G.take("Milk → Молочко.\n\nГотово!\n\n[+] Milk = Молочко | кошка, она\n[+] Unity = не переводить")
check("they are taken out of the answer", text == "Milk → Молочко.\n\nГотово!" and new == [("Milk", "Молочко", "кошка, она", G.ME), ("Unity", "", "", G.ME)], (text, new))
check("an answer without them is not touched", G.take("a\n\n") == ("a\n\n", []))

# ---------------------------------------------------------------- поправила перевод: что запомнить
check("a short label is remembered whole", G.suggest("Cancel", "Отмена", "Отменить") == {"source": "Cancel", "target": "Отменить"} and G.suggest("Save / As", "Сохранить", "Сохранить как") == {"source": "Save As", "target": "Сохранить как"})
check("one word in a phrase: which one it was in the original, she shows", G.suggest("Milk went to the garden.", "Молоко ушло в сад.", "Молочко ушло в сад.") == {"target": "Молочко", "options": ["Milk", "went", "to", "the", "garden"]},
      G.suggest("Milk went to the garden.", "Молоко ушло в сад.", "Молочко ушло в сад."))
check("the phrase was rewritten, or nothing changed: nothing to remember", G.suggest("Milk went to the garden.", "Молоко ушло в сад.", "В саду теперь гуляет кто-то другой.") is None and G.suggest("Cancel", "Отмена", "ОТМЕНА") is None
      and G.suggest("Where is she now, I wonder.", "Где она сейчас.", "Где сейчас.") is None)

# ---------------------------------------------------------------- что было раньше
g.remember(n, [("Menu", "Меню"), ("Where have / you been?", "Где ты / была?"), ("Save", "Сохранить"), ("何処へ行くの?", "Куда ты?"), ("Yes!", "Да!")])
check("lines are remembered, buttons are not", g.tail(n) == [("Where have you been?", "Где ты была?"), ("何処へ行くの?", "Куда ты?"), ("Yes!", "Да!")], g.tail(n))
g.remember(n, [("Where have you been?", "Где ты пропадала?")])
check("the same line again: the new translation, once", g.tail(n)[-1] == ("Where have you been?", "Где ты пропадала?") and len(g.tail(n)) == 3)
g.remember(n, [(f"Line number {i}.", "x" * 200) for i in range(200)])
t = g.tail(n)
check("only the last ones, and not too long", t[-1][0] == "Line number 199." and sum(len(a) + len(z) for a, z in t) <= G.TAIL_CHARS and g.book(n)["tail"] == G.TAIL_LINES)
g.remember(G.COMMON, [("One two three.", "Раз два три.")])
check("ordinary translation is not remembered", g.tail(G.COMMON) == [])
g.forget(n)
check("the context can be forgotten, the words stay", g.tail(n) == [] and g.book(n)["words"])
check("a novel is deleted with its words", g.drop(n) and not g.has(n) and [w.source for w in g.words(n, "ru")] == ["Unity", "Save"])
many = [threading.Thread(target=lambda i=i: g.put(G.COMMON, f"Слово{i}", str(i))) for i in range(24)]
[x.start() for x in many]
[x.join() for x in many]
check("from several threads at once: nothing is lost", len(G.Glossary(PATH).book(G.COMMON)["words"]) == 26)

print("\nfails:", fails)
sys.exit(1 if fails else 0)
