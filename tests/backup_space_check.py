"""Backups on a full disk: python tests/backup_space_check.py — offline, in-process, temp SQLite database.

A not enough free space → NoSpace with a clear message, nothing written (no temp folder, no .zip.part).
B the zip fails half way (disk full) → the error is raised, no .zip.part and no temp folder left behind.
C the SQLite copy fails → the copy's connection is closed (on Windows an open handle keeps the temp folder from being removed).
D a normal backup still works afterwards.
E the scheduled-backup loop waits 30 minutes after a failure instead of retrying every 30 seconds.
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_bkspace_')
for k in ('MOM_DB', 'MES_DB', 'HM_DATA', 'MOM_BACKUP_DIR', 'MES_BACKUP_DIR'):
    os.environ.pop(k, None)
BK = os.path.join(TMP, 'backups')
os.environ.update({'MOM_DATA': TMP, 'MOM_BACKUP_DIR': BK, 'MOM_DEMO': '0', 'MOM_LANG': 'zh'})

from smartmom import backup, db, migrations  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
migrations.upgrade(db.engine)

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, (str(detail)[:300] if (not cond and detail not in (None, '')) else ''), flush=True)


def leftovers():
    os.makedirs(backup.backup_dir(), exist_ok=True)
    return sorted(n for n in os.listdir(backup.backup_dir()) if n.startswith('hm_bk_') or n.endswith('.part'))


# A
real_du = backup.shutil.disk_usage
backup.shutil.disk_usage = lambda p: real_du(p)._replace(free=10 << 20)
try:
    backup.create('manual', 'A')
    ok('A not enough space: refused', False, 'no error')
except backup.NoSpace as ex:
    ok('A not enough space: NoSpace with a clear message', '磁盘空间不够' in str(ex) and 'GB' in str(ex), ex)
ok('A nothing written', leftovers() == [], leftovers())
backup.shutil.disk_usage = real_du

# B
real_write = backup.zipfile.ZipFile.write


def full_disk(self, *a, **k):
    raise OSError(28, 'No space left on device')


backup.zipfile.ZipFile.write = full_disk
try:
    backup.create('manual', 'B')
    ok('B zip fails: error raised', False, 'no error')
except OSError:
    ok('B zip fails: error raised', True)
ok('B no .zip.part and no temp folder left', leftovers() == [], leftovers())
backup.zipfile.ZipFile.write = real_write

# C
closed = []
real_connect = backup.sqlite3.connect


class NotAConnection:
    """Passed as the backup target: sqlite3's backup() raises TypeError, like a copy that fails half way."""

    def close(self):
        closed.append(True)


backup.sqlite3.connect = lambda *a, **k: NotAConnection()
try:
    backup.create('manual', 'C')
    ok('C copy fails: error raised', False, 'no error')
except Exception:
    ok('C copy fails: error raised', True)
backup.sqlite3.connect = real_connect
ok('C the copy connection is closed after a failed copy', closed == [True], closed)
ok('C no temp folder left', leftovers() == [], leftovers())

# D
b = backup.create('manual', 'D')
ok('D a normal backup still works', b and os.path.exists(os.path.join(backup.backup_dir(), b['file'])) and leftovers() == [], (b, leftovers()))

# E
src = open(os.path.join(ROOT, 'smartmom', 'app.py'), encoding='utf-8').read()
loop = src[src.index('async def _backup_loop'):]
loop = loop[:loop.index('\n\n\n')]
ok('E the scheduled loop backs off for 30 minutes after a failure', 'wait = 30 * 60' in loop and 'await asyncio.sleep(wait)' in loop, loop[-400:])

bad = [n for n, c in results if not c]
print(('FAILED ' + str(len(bad)) + ': ' + '; '.join(bad)) if bad else f'ALL PASS {len(results)}')
sys.exit(1 if bad else 0)
