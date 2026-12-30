"""Распаковка установщиков Inno Setup любой версии (библиотека binary-refinery, свой venv /opt/inno).

innoextract из Ubuntu знает версии только до 6.0.5. Запускает worker.py отдельным процессом:
    /opt/inno/bin/python -I inno_unpack.py <файл> <папка> <макс. байт> <макс. файлов>        (пароль — в stdin)
Файлы установщика ложатся в папку как есть, его сценарий — в _setup/script.txt. Коды: 0 — всё, 1 — ничего, 2 — часть.
"""
import re
import resource
import sys
from pathlib import Path

from refinery.lib.inno.archive import InnoArchive, InvalidPassword


def safe_path(name, used):
    """Путь из установщика → относительный путь внутри папки: без «..», дисков и повторов."""
    parts = [re.sub(r'[\x00-\x1f<>:"|?*]', "_", p)[:150] for p in re.split(r"[\\/]+", name) if p not in ("", ".", "..")]
    base = "/".join(parts) or "file"
    out, n = base, 1
    while out.lower() in used:
        n += 1
        out = f"{n}_/{base}"
    used.add(out.lower())
    return out


def main(src, outdir, max_bytes, max_files, password):
    out = Path(outdir)
    # Огромный установщик не должен съесть память контейнера: не хватило — worker.py возьмёт innoextract
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    inno = InnoArchive(bytearray(Path(src).read_bytes()))
    files = [f for f in inno.files if not f.dupe]
    total = sum(f.size for f in files)
    if total > max_bytes or len(files) > max_files:
        sys.exit(f"внутри {total // 1024**2} МБ и {len(files)} файлов — больше лимита")
    used, bad = set(), []

    def save(rel, data):
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    try:
        if script := inno.ifps:
            save("_setup/script.txt", script.disassembly().encode())
            used.add("_setup/script.txt")
    except Exception as e:
        bad.append(f"сценарий: {e}")
    # Все файлы одного сжатого куска заявляем сразу: тогда он распаковывается один раз
    todo = [(f, inno.extractor(f, password or None)) for f in files][::-1]
    saved = 0
    while todo:
        f, read = todo.pop()
        try:
            save(safe_path(f.path, used), inno.check_file(f, read()))
            saved += 1
        except InvalidPassword:
            sys.exit("password: содержимое под паролем")
        except Exception as e:
            bad.append(f"{f.path}: {str(e)[:100]}")
    print(f"файлов: {saved} из {len(files)}")
    if bad:
        print("; ".join(bad[:5]), file=sys.stderr)
    sys.exit(0 if not bad else 2 if saved else 1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.stdin.read())
