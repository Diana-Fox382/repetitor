"""Сверка разбора scriptcheck.py с настоящим разборщиком JavaScript (acorn) на случайных программах.

Проверка скриптов Illustrator держится на том, что scriptcheck читает текст так же, как сам JavaScript:
где строка, где комментарий, где регулярное выражение, а где деление, и какие [ значат obj[...].
Если прочтения разойдутся, код можно спрятать от проверки. Этот тест генерирует тысячи программ
с каверзными местами и сравнивает границы всех частей и места obj[...] с acorn.

Нужны node и acorn: `npm install acorn` в любой папке, путь к node_modules/acorn в REPETITOR_ACORN
(или acorn, который node находит сам). Без них тест пропускается. Запуск: python tests/fuzz_scriptcheck.py [число программ]
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scriptcheck as sc  # noqa: E402

NODE = r"""
const acorn = require(process.argv[2]);
const progs = JSON.parse(require('fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(progs.map(src => {
  const toks = []; let ast;
  try {
    ast = acorn.parse(src, {ecmaVersion: 5, sourceType: 'script', allowReturnOutsideFunction: true, onToken: t => {
      const l = t.type.label;
      toks.push([t.start, t.end, l === 'regexp' ? 'regex' : l === 'string' ? 'str' : l === 'num' ? 'num'
        : (t.type.keyword || l === 'name') ? 'name' : 'punct']); }});
  } catch (e) { return null; }
  toks.pop();
  const members = [];
  (function walk(n) {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'MemberExpression' && n.computed) {
      const t = toks.find(t => t[0] >= n.object.end && t[1] <= n.property.start && src.slice(t[0], t[1]) === '[');
      members.push(t ? t[0] : -1);
    }
    for (const k in n) { const v = n[k]; if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v.type === 'string') walk(v); }
  })(ast);
  return {toks, members: members.sort((a, b) => a - b)};
})));
"""

NAMES = ["a", "b", "x", "i", "n", "s", "obj", "items", "pts", "дом", "$a", "_b"]


def sp():
    return random.choice(["", " ", " ", "  ", "\n", " /* c */ ", "\t", " // к\n"])


def regex():
    body = random.choice(["a", "a\\/b", "[abc]", "[^\\]x]", "\\d+", "x*y?", "(a|b)", "[\\/]", "[*]", "a\\\\"])
    return "/" + body + "/" + random.choice(["", "g", "gi", "m"])


def prim(d):
    r = random.random()
    if r < 0.30:
        return random.choice(NAMES)
    if r < 0.42:
        return str(random.choice([0, 1, 2, 10, 3.5, ".5", "0x1F", "1e3"]))
    if r < 0.52:
        return random.choice(['"a/b"', "'/*'", '"//"', "'x\\'y'", '"\\"/"', "'[/]'", '"File"', "''", '"<!"'])
    if r < 0.62:
        return regex()
    if r < 0.70:
        return "[" + ", ".join(expr(d + 1) for _ in range(random.randint(0, 3))) + "]"
    if r < 0.82:
        return "(" + expr(d + 1) + ")"
    if r < 0.86:
        return "this"
    return random.choice(["null", "true", "false"])


def postfix(d):
    e = prim(d)
    for _ in range(random.randint(0, 3)):
        r = random.random()
        if r < 0.35:
            e += sp() + "[" + sp() + expr(d + 1) + sp() + "]"
        elif r < 0.6:
            e += sp() + "." + sp() + random.choice(["a", "length", "if", "in", "x", "typeof", "push"])
        else:
            e += sp() + "(" + ", ".join(expr(d + 1) for _ in range(random.randint(0, 2))) + ")"
    return e


def unary(d):
    if random.random() < 0.12:
        return random.choice(["typeof ", "!", "-", "void ", "~", "new "]) + sp() + unary(d)
    return postfix(d)


def expr(d=0):
    if d > 3:
        return random.choice(NAMES)
    e = unary(d)
    for _ in range(random.randint(0, 2)):
        op = random.choice(["/", "/", "*", "+", "-", "<", ">", "<=", "==", "===", "&&", "||", "%", " in ", " instanceof "])
        e += sp() + op + sp() + unary(d + 1)
    if random.random() < 0.06:
        e = random.choice(NAMES) + sp() + random.choice(["=", "/=", "+="]) + sp() + e
    if random.random() < 0.05:
        e = e + " ? " + expr(d + 1) + " : " + expr(d + 1)
    return e


def stmt(d=0):
    if d > 3:
        return random.choice(NAMES) + ";"
    r = random.random()
    if r < 0.40:
        return expr(d) + random.choice([";", ";", "\n"])
    if r < 0.52:
        return "var " + random.choice(NAMES) + " = " + expr(d) + ";"
    if r < 0.62:
        return "if (" + expr(d + 1) + ")" + sp() + stmt(d + 1) + (" else " + stmt(d + 1) if random.random() < 0.3 else "")
    if r < 0.68:
        return "while (" + expr(d + 1) + ")" + sp() + stmt(d + 1)
    if r < 0.74:
        return "for (var i = 0; i < n; i++)" + sp() + stmt(d + 1)
    if r < 0.80:
        return "return" + random.choice([" ", "\n"]) + expr(d + 1) + ";"
    if r < 0.86:
        return "{" + sp() + stmt(d + 1) + sp() + stmt(d + 1) + sp() + "}"
    if r < 0.93:
        return "try { " + stmt(d + 1) + " } catch (e) { " + stmt(d + 1) + " }"
    return "do " + stmt(d + 1) + " while (" + expr(d + 1) + ");"


def acorn_path():
    p = os.environ.get("REPETITOR_ACORN")
    if p:
        return p
    if shutil.which("node"):
        r = subprocess.run(["node", "-e", "console.log(require.resolve('acorn'))"], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout.strip()
    return ""


def main() -> int:
    acorn = acorn_path()
    if not acorn or not shutil.which("node"):
        print("SKIP нужны node и acorn (npm install acorn, путь в REPETITOR_ACORN)")
        return 0
    random.seed(20261222)
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
    progs = ["\n".join(stmt() for _ in range(random.randint(1, 4))) for _ in range(count)]
    js = Path(tempfile.mkdtemp()) / "acorn_tokens.js"
    js.write_text(NODE, encoding="utf-8")
    res = json.loads(subprocess.run(["node", str(js), acorn], input=json.dumps(progs), capture_output=True,
                                    text=True, check=True).stdout)
    compared = fails = 0
    for src, a in zip(progs, res):
        try:
            toks = sc.tokenize(src)
        except sc.ScriptProblem:
            continue  # отказ всегда безопасен
        if a is None:
            continue  # acorn не принял: и Illustrator не запустит
        compared += 1
        ours = [[t.start, t.end, t.kind] for t in toks]
        members = sorted(t.start for t in toks if t.kind == "punct" and t.value == "[" and t.member)
        if ours != a["toks"] or members != a["members"]:
            fails += 1
            if fails <= 5:
                print("FAIL разбор разошёлся с acorn:", repr(src[:300]))
    print(f"OK   сравнено программ: {compared}" if compared else "FAIL ни одной программы не сравнено")
    fails += 0 if compared else 1
    print(f"\nfails: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
