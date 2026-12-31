#!/usr/bin/env python3
"""Сборка и подпись .wgt: tizen package спрашивает пароли в консоли (связки ключей на сервере нет)."""
import os, pty, sys, time, select
pw = open(os.path.expanduser('~/.config/homelab/tizen-cert-password')).read().strip()
env = {k: v for k, v in os.environ.items() if k not in ('DBUS_SESSION_BUS_ADDRESS', 'DISPLAY', 'WAYLAND_DISPLAY')}
here = os.path.dirname(os.path.abspath(__file__))
import re, shutil
# tizen каждый раз вписывает в профиль пути к .pwd (их нет без связки ключей) — обнуляем, чтобы спросил пароль
prof = os.path.expanduser('~/tizen-studio-data/profile/profiles.xml')
xml = open(prof).read()
open(prof, 'w').write(re.sub(r'password="[^"]*\.pwd"', 'password=""', xml))
shutil.rmtree(os.path.join(here, 'out'), ignore_errors=True)
for f in ('author-signature.xml', 'signature1.xml', '.manifest.tmp'):  # старые подписи в src ломают новую
    if os.path.exists(os.path.join(here, 'src', f)): os.remove(os.path.join(here, 'src', f))
pid, fd = pty.fork()
if pid == 0:
    os.chdir(here)
    os.execvpe(os.path.expanduser('~/tizen-studio/tools/ide/bin/tizen'),
               ['tizen', 'package', '-t', 'wgt', '-s', 'hometube', '-o', 'out', '--', 'src'], env)
buf = b''; end = time.time() + 120
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 1)
    if not r: continue
    try: chunk = os.read(fd, 1024)
    except OSError: break
    if not chunk: break
    buf += chunk
    low = buf.lower()
    if low.rstrip().endswith(b'password:'):
        answer = pw if b'author' in low.splitlines()[-1] else 'tizenpkcs12passfordsigner'
        os.write(fd, (answer + '\n').encode()); buf = b''
    elif low.rstrip().endswith(b'?') and b'(n)' in low:
        os.write(fd, b'N\n'); buf = b''
_, status = os.waitpid(pid, 0)
print('готово' if os.path.isdir(os.path.join(here, 'out')) else 'ошибка: см. ~/tizen-studio-data/cli/logs/cli.log')
sys.exit(os.waitstatus_to_exitcode(status))
