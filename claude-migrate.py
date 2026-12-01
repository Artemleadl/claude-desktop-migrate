#!/usr/bin/env python3
"""
claude-migrate.py: копия и перенос локальных данных Claude Desktop между организациями или аккаунтами
на одном компьютере. Ни к чьим аккаунтам не привязан: всё определяет по папкам на диске.

Запуск без параметров открывает меню. Команды:
  export   Сохранить копию: диалоги и скилы в архивы, список скилов в текстовые файлы.
           Только читает. Результат: папка ~/claude-export/
  migrate  Перенести локальные диалоги (вкладки Code и Cowork), проекты и их память
           из одного профиля (аккаунт + организация) в другой. Источник только читается.
  undo     Отменить последний migrate: удалить всё, что он создал.
  list     Показать профили, найденные на этом компьютере.

Параметры:
  --from N    профиль-источник: номер из списка или первые символы номера организации
  --to N      профиль-цель: так же
  --dry-run   показать план и ничего не делать
  --yes       не спрашивать подтверждение (нужны --from и --to)

Чего скрипт НЕ переносит (этого нет на диске, оно хранится на сервере Anthropic):
  облачные диалоги Cowork, запланированные задачи, обычные чаты, серверные проекты.
"""
import argparse, glob, hashlib, json, os, re, shutil, subprocess, sys, time

HOME = os.path.expanduser('~')
CODE, COWORK = 'claude-code-sessions', 'local-agent-mode-sessions'
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def desktop_dir():
    if os.environ.get('CLAUDE_DESKTOP_DIR'):
        return os.environ['CLAUDE_DESKTOP_DIR']
    if sys.platform == 'darwin':
        return os.path.join(HOME, 'Library/Application Support/Claude')
    if sys.platform.startswith('win'):
        return os.path.join(os.environ.get('APPDATA', os.path.join(HOME, 'AppData/Roaming')), 'Claude')
    return os.path.join(os.environ.get('XDG_CONFIG_HOME', os.path.join(HOME, '.config')), 'Claude')


BASE = desktop_dir()
CLI = os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(HOME, '.claude')
OUT = os.environ.get('CLAUDE_EXPORT_DIR') or os.path.join(HOME, 'claude-export')
WORK = os.path.join(OUT, 'work')
MANIFEST = os.path.join(WORK, 'migration-manifest.json')


def die(msg):
    sys.exit('СТОП: ' + msg)


def desktop_running():
    if os.environ.get('CLAUDE_MIGRATE_SKIP_RUNNING_CHECK'):
        return False
    try:
        if sys.platform.startswith('win'):
            out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq Claude.exe'], capture_output=True, text=True).stdout
            return 'Claude.exe' in out
        return subprocess.run(['pgrep', '-x', 'Claude'], capture_output=True).returncode == 0
    except OSError:
        return False


def newest(d):
    t = 0
    for r, _, fs in os.walk(d):
        for f in fs:
            if not f.startswith('.'):
                try:
                    t = max(t, os.path.getmtime(os.path.join(r, f)))
                except OSError:
                    pass
    return t


def titles(d, limit=3):
    items = []
    for f in glob.glob(os.path.join(d, 'local_*.json')):
        try:
            j = json.load(open(f, encoding='utf-8'))
            t = j.get('title')
            if t:
                items.append((int(j.get('lastActivityAt') or j.get('createdAt') or 0), str(t)))
        except Exception:
            pass
    return [t for _, t in sorted(items, reverse=True)[:limit]]


def profiles():
    """Профиль = пара (аккаунт, организация), у которой есть папка в данных Desktop."""
    res = {}
    for root in (CODE, COWORK):
        for d in glob.glob(os.path.join(BASE, root, '*', '*')):
            acc, org = os.path.basename(os.path.dirname(d)), os.path.basename(d)
            if not (UUID.match(acc) and UUID.match(org)):
                continue
            e = res.setdefault((acc, org), {'code': 0, 'cowork': 0, 'last': 0, 'titles': []})
            e['code' if root == CODE else 'cowork'] = len(glob.glob(os.path.join(d, 'local_*.json')))
            e['last'] = max(e['last'], newest(d))
            e['titles'] += titles(d)
    return sorted(res.items(), key=lambda kv: -kv[1]['last'])


def show(ps, marks=None):
    marks = marks or {}
    accs = len({k[0] for k, _ in ps})
    print(f'Профили Claude Desktop на этом компьютере (аккаунтов: {accs}):')
    for i, ((acc, org), e) in enumerate(ps, 1):
        when = time.strftime('%d.%m.%Y %H:%M', time.localtime(e['last'])) if e['last'] else 'нет записей'
        print(f"  {i}. организация {org[:8]} (аккаунт {acc[:8]})  Code: {e['code']}  Cowork: {e['cowork']}  "
              f"последняя запись: {when}  {marks.get((acc, org), '')}")
        if e['titles']:
            print('       диалоги: ' + '; '.join(t[:40] for t in e['titles'][:3]))
    print('  Подсказка: профиль, выбранный в Desktop сейчас, обычно первый в списке (в него писали последним).')


def resolve(ps, val, what):
    if val.isdigit() and 1 <= int(val) <= len(ps):
        return ps[int(val) - 1][0]
    if val.isdigit() and len(val) < 4:
        die(f'{what}: в списке нет профиля с номером {val}. Номера: от 1 до {len(ps)}.')
    m = [k for k, _ in ps if k[1].startswith(val) or (k[0][:8] + '/' + k[1]).startswith(val)]
    if len(m) != 1:
        die(f'{what}: по «{val}» найдено профилей: {len(m)}. Укажите номер из списка.')
    return m[0]


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        die('нет ввода. Запустите скрипт из терминала или задайте --from и --to.')


def confirm(args, question):
    if args.dry_run:
        print('\n--dry-run: ничего не сделано.')
        sys.exit(0)
    if not args.yes and ask(f'\n{question} [y/N] ').lower() not in ('y', 'yes', 'д', 'да'):
        sys.exit('Отменено.')


def load_manifest():
    if os.path.exists(MANIFEST):
        return json.load(open(MANIFEST, encoding='utf-8'))
    return {'created': []}


def stamped(path, word):
    # имя для отложенного списка; не затирает прежний, даже если два запуска попали в одну секунду
    name, i = f"{path}.{word}-{time.strftime('%Y%m%d-%H%M%S')}", 0
    while os.path.exists(name if not i else f'{name}-{i}'):
        i += 1
    return name if not i else f'{name}-{i}'


def save_manifest(man):
    man['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
    tmp = MANIFEST + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    os.replace(tmp, MANIFEST)


def copy_tree_atomic(src, dst, fix=None):
    """Копия через временную папку: оборванная копия не выглядит как готовая."""
    tmp = dst + '.partial'
    if os.path.lexists(tmp):
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp, symlinks=True)
    if fix:
        fix(tmp)
    os.rename(tmp, dst)


def cmd_list(args):
    ps = profiles()
    if not ps:
        die(f'данные Claude Desktop не найдены в {BASE}')
    show(ps)


def cmd_export(args):
    day = time.strftime('%Y-%m-%d')
    dialogs = [p for p in (os.path.join(CLI, 'projects'), os.path.join(BASE, COWORK), os.path.join(BASE, CODE)) if os.path.exists(p)]
    skills = []
    for top in (CLI, BASE):
        for r, ds, fs in os.walk(top):
            ds[:] = [d for d in ds if d != 'node_modules']
            if 'SKILL.md' in fs:
                skills.append(r)
    extra = [p for p in (os.path.join(CLI, x) for x in ('agents', 'commands', 'CLAUDE.md')) if os.path.exists(p)]
    if not dialogs and not skills:
        die('не найдено ни диалогов, ни скилов')
    print('Будет сохранено в', OUT)
    for p in dialogs:
        print('  диалоги:', p)
    print('  скилов (папок с SKILL.md):', len(skills), '| дополнительно:', len(extra), 'папок и файлов настроек')
    confirm(args, 'Создать архивы?')
    if desktop_running():
        print('Замечание: Claude Desktop открыт. Копия получится, но надёжнее закрыть его и повторить.')
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'skills.txt'), 'w', encoding='utf-8') as f:
        for s in sorted(skills):
            desc = ''
            for line in open(os.path.join(s, 'SKILL.md'), errors='ignore', encoding='utf-8'):
                if line.startswith('description:'):
                    desc = line.strip()[:200]
                    break
            f.write(f'{s} | {desc}\n')
    names = {}
    for s in skills:
        names[os.path.basename(s)] = names.get(os.path.basename(s), 0) + 1
    with open(os.path.join(OUT, 'skills-unique.txt'), 'w', encoding='utf-8') as f:
        for n, c in sorted(names.items(), key=lambda kv: (-kv[1], kv[0])):
            f.write(f'{c:4} {n}\n')

    def pack(name, paths):
        lst = os.path.join(OUT, name + '.paths.txt')
        with open(lst, 'w', encoding='utf-8') as f:
            for p in paths:
                f.write(os.path.relpath(p, HOME) + '\n')
        arc = os.path.join(OUT, f'{name}-{day}.tar.gz')
        rc = subprocess.run(['tar', '-czf', arc, '-C', HOME, '-T', lst]).returncode
        if rc not in (0, 1) or not os.path.exists(arc):
            die(f'tar завершился с ошибкой {rc}, архив {arc} может быть неполным')
        note = '  (часть файлов менялась во время чтения: закройте Claude и повторите, если нужна точная копия)' if rc == 1 else ''
        print(f'  создан: {arc}  {os.path.getsize(arc) / 1e6:.0f} МБ{note}')
    if dialogs:
        pack('claude-dialogs', dialogs)
    if skills or extra:
        pack('claude-skills-all', sorted(skills) + extra)
    print(f'  список скилов: skills.txt ({len(skills)} строк), без повторов: skills-unique.txt ({len(names)})')
    print('ВНИМАНИЕ: в архиве диалогов могут быть личные данные и ключи. Не кладите его в общий доступ.')


def write_json_atomic(path, data, indent=2):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


def md5(path):
    return hashlib.md5(open(path, 'rb').read()).hexdigest()


def clean(d, has_history):
    if has_history:
        d['transcriptUnavailable'] = False
    for k in ('bridgeSessionIds', 'priorErrorMark'):
        d.pop(k, None)


def swap_bytes(b, pairs):
    for a, z in pairs:
        if a != z:
            b = b.replace(a.encode(), z.encode())
    return b


def swap_str(s, pairs):
    for a, z in pairs:
        if a != z:
            s = s.replace(a, z)
    return s


def cmd_migrate(args):
    ps = profiles()
    if len(ps) < 2:
        die('найден только один профиль, переносить некуда. Откройте Claude Desktop под нужной организацией '
            'или аккаунтом хотя бы раз, закройте его и запустите скрипт снова.')
    if args.source and args.to:
        src, dst = resolve(ps, args.source, '--from'), resolve(ps, args.to, '--to')
    else:
        if args.yes:
            die('с --yes нужно указать --from и --to')
        show(ps)
        src = resolve(ps, args.source or ask('\nНомер профиля, ИЗ которого переносим: '), 'источник')
        dst = resolve(ps, args.to or ask('Номер профиля, В который переносим: '), 'цель')
    if src == dst:
        die('источник и цель совпадают')
    print()
    show(ps, {src: '<== ИСТОЧНИК', dst: '<== ЦЕЛЬ'})
    (sa, so), (da, do) = src, dst
    pairs = [(so, do), (sa, da)]
    code_s, code_d = os.path.join(BASE, CODE, sa, so), os.path.join(BASE, CODE, da, do)
    cw_s, cw_d = os.path.join(BASE, COWORK, sa, so), os.path.join(BASE, COWORK, da, do)
    code_src = sorted(glob.glob(os.path.join(code_s, 'local_*.json')))
    cw_src = sorted(glob.glob(os.path.join(cw_s, 'local_*.json')))
    todo_code = [f for f in code_src if not os.path.exists(os.path.join(code_d, os.path.basename(f)))]
    todo_cw = [f for f in cw_src if not os.path.exists(os.path.join(cw_d, os.path.basename(f)))]
    has_spaces = os.path.exists(os.path.join(cw_s, 'spaces.json'))
    print(f'\nПлан: диалогов Code к переносу {len(todo_code)} из {len(code_src)}, '
          f'Cowork {len(todo_cw)} из {len(cw_src)}, проекты и память: {"да" if has_spaces else "нет"}')
    confirm(args, 'Перенести?')
    if desktop_running():
        die('Claude Desktop открыт. Закройте его полностью (на Mac: Cmd+Q) и запустите команду снова.')
    os.makedirs(WORK, exist_ok=True)
    if os.path.exists(MANIFEST):
        old = load_manifest()
        if (old.get('from'), old.get('to')) not in ((None, None), ('/'.join(src), '/'.join(dst))):
            os.rename(MANIFEST, stamped(MANIFEST, 'prev'))
    man = load_manifest()
    man.update({'from': '/'.join(src), 'to': '/'.join(dst), 'base': BASE})

    def created(p):
        if p not in man['created']:
            man['created'].append(p)
            save_manifest(man)

    def ensure_dir(d):
        # создаёт папку и запоминает каждую новую, чтобы отмена не удаляла папки, существовавшие раньше
        missing = []
        while not os.path.isdir(d):
            missing.append(d)
            d = os.path.dirname(d)
        for m in reversed(missing):
            dirs = man.setdefault('created_dirs', [])
            if m not in dirs:
                dirs.append(m)
                save_manifest(man)
            os.mkdir(m)
    ensure_dir(code_d)
    ensure_dir(cw_d)
    n = h = 0
    for f in todo_code:
        d = json.load(open(f, encoding='utf-8'))
        has = bool(glob.glob(os.path.join(CLI, 'projects', '*', str(d.get('cliSessionId')) + '.jsonl')))
        clean(d, has)
        to = os.path.join(code_d, os.path.basename(f))
        created(to)
        write_json_atomic(to, d, indent=None)
        n += 1
        h += has
        print('  Code  ', 'с историей ' if has else 'без истории', '|', d.get('title'))
    c = 0
    for f in todo_cw:
        sid = os.path.basename(f)[:-5]
        d = json.load(open(f, encoding='utf-8'))
        sdir, ddir = os.path.join(cw_s, sid), os.path.join(cw_d, sid)
        if os.path.isdir(sdir) and not os.path.exists(ddir):
            def fix(root):
                for r, ds, fs in os.walk(root, topdown=False):
                    for x in fs:
                        p = os.path.join(r, x)
                        if x.endswith(('.json', '.jsonl')) and not os.path.islink(p):
                            b = open(p, 'rb').read()
                            nb = swap_bytes(b, pairs)
                            if nb != b:
                                open(p, 'wb').write(nb)
                    for x in ds:
                        nx = swap_str(x, pairs)
                        if nx != x and not os.path.islink(os.path.join(r, x)):
                            os.rename(os.path.join(r, x), os.path.join(r, nx))
            created(ddir)
            copy_tree_atomic(sdir, ddir, fix)
        d2 = json.loads(swap_str(json.dumps(d, ensure_ascii=False), pairs))
        clean(d2, True)
        to = os.path.join(cw_d, sid + '.json')
        created(to)
        write_json_atomic(to, d2, indent=None)
        c += 1
        print('  Cowork |', d.get('title'))
    added, mem = [], 0
    sp_src, sp_dst = os.path.join(cw_s, 'spaces.json'), os.path.join(cw_d, 'spaces.json')
    if has_spaces:
        sp = json.load(open(sp_src, encoding='utf-8'))
        for s in sp.get('spaces', []):
            s.pop('migration', None)
        if os.path.exists(sp_dst):
            cur = json.load(open(sp_dst, encoding='utf-8'))
            have = {s.get('id') for s in cur.get('spaces', [])}
            new = [s for s in sp.get('spaces', []) if s.get('id') not in have]
            if new:
                rec = man.get('spaces_added')
                if not rec:
                    # первый раз трогаем чужой файл: сохраняем его исходный вид, один раз
                    bak, i = sp_dst + '.before-migrate', 0
                    while os.path.exists(bak):
                        i += 1
                        bak = f'{sp_dst}.before-migrate-{i}'
                    shutil.copy2(sp_dst, bak)
                    rec = man['spaces_added'] = {'file': sp_dst, 'ids': [], 'created_file': False, 'original': bak}
                    save_manifest(man)
                elif rec.get('written_md5') != md5(sp_dst):
                    # между переносами файл меняли (например, в Desktop создали проект):
                    # отмена больше не возвращает файл целиком, а убирает только перенесённые проекты
                    rec['dirty'] = True
                cur.setdefault('spaces', []).extend(new)
                rec['ids'] += [s.get('id') for s in new if s.get('id') not in rec['ids']]
                rec['written_md5'] = None               # до конца записи файл считается изменённым
                save_manifest(man)
                write_json_atomic(sp_dst, cur)
                rec['written_md5'] = md5(sp_dst)
                save_manifest(man)
            added = [s.get('name') for s in new]
        else:
            ids = [s.get('id') for s in sp.get('spaces', [])]
            rec = man.get('spaces_added')
            if rec:
                # список уже создавался переносом, но файл с тех пор удалили: пишем заново, отмена только по id
                rec['dirty'] = True
                rec['ids'] += [i for i in ids if i not in rec['ids']]
                rec['written_md5'] = None
            else:
                rec = man['spaces_added'] = {'file': sp_dst, 'ids': ids, 'created_file': True, 'written_md5': None}
            save_manifest(man)
            write_json_atomic(sp_dst, sp)
            rec['written_md5'] = md5(sp_dst)
            save_manifest(man)
            added = [s.get('name') for s in sp.get('spaces', [])]
    for sd in glob.glob(os.path.join(cw_s, 'spaces', '*')):
        td = os.path.join(cw_d, 'spaces', os.path.basename(sd))
        if not os.path.exists(td):
            ensure_dir(os.path.dirname(td))
            created(td)
            copy_tree_atomic(sd, td)
            mem += sum(len(fs) for _, _, fs in os.walk(td))
    save_manifest(man)
    print(f'\nИтог: Code перенесено {n} (с историей {h}), Cowork {c}, проекты добавлены: {added}, файлов памяти: {mem}')
    print('Список созданного (для отмены командой undo):', MANIFEST)
    print('Дальше: откройте Claude Desktop, выберите профиль-цель и проверьте вкладки Code и Cowork.')
    print('НЕ перенесено (хранится на сервере Anthropic): облачные диалоги Cowork, запланированные задачи, обычные чаты.')


def cmd_undo(args):
    if not os.path.exists(MANIFEST):
        die('отменять нечего, не найден список созданного: ' + MANIFEST)
    man = load_manifest()
    base = os.path.realpath(man.get('base') or BASE)
    tail = os.sep + (man.get('to') or '').replace('/', os.sep) + os.sep
    paths = [p if os.path.isabs(p) else os.path.join(base, p) for p in man.get('created', [])]
    safe = [p for p in paths if os.path.realpath(p).startswith(base + os.sep) and (tail == os.sep * 2 or tail in os.path.realpath(p) + os.sep)]
    print(f'Будет удалено путей: {len(safe)} из {len(paths)} (только внутри папок профиля-цели {man.get("to", "")[-36:][:8]})')
    print('Внимание: вместе с перенесённым удалится и то, что вы успели дописать в этих диалогах и в памяти перенесённых проектов в профиле-цели.')
    confirm(args, 'Удалить перенесённое?')
    if desktop_running():
        die('Claude Desktop открыт. Закройте его полностью (на Mac: Cmd+Q) и запустите команду снова.')
    n = 0
    for p in safe:
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
            n += 1
        elif os.path.lexists(p):
            os.remove(p)
            n += 1
    rec = man.get('spaces_added')
    if rec and os.path.exists(rec['file']) and os.path.realpath(rec['file']).startswith(base + os.sep):
        untouched = not rec.get('dirty') and bool(rec.get('written_md5')) and rec['written_md5'] == md5(rec['file'])
        orig = rec.get('original')
        if untouched and rec.get('created_file'):
            os.remove(rec['file'])                      # файл создан переносом и не менялся
        elif untouched and orig and os.path.exists(orig):
            shutil.copy2(orig, rec['file'])             # возвращаем исходный вид байт в байт
        else:
            # файл менялся после переноса (например, в Desktop создали проект): убираем только перенесённые
            cur = json.load(open(rec['file'], encoding='utf-8'))
            keep = [s for s in cur.get('spaces', []) if s.get('id') not in set(rec.get('ids', []))]
            if rec.get('created_file') and not keep:
                os.remove(rec['file'])
            else:
                cur['spaces'] = keep
                write_json_atomic(rec['file'], cur)
    if rec and rec.get('original') and os.path.exists(rec['original']):
        os.remove(rec['original'])
    for p in safe:
        for junk in (p + '.partial', p + '.tmp'):
            if os.path.isdir(junk) and not os.path.islink(junk):
                shutil.rmtree(junk)
            elif os.path.lexists(junk):
                os.remove(junk)
    for d in sorted(man.get('created_dirs', []), key=len, reverse=True):
        if os.path.realpath(d).startswith(base + os.sep):
            try:
                os.rmdir(d)                             # только папки, созданные переносом, и только пустые
            except OSError:
                pass
    os.rename(MANIFEST, stamped(MANIFEST, 'undone'))
    print('Удалено:', n)


def menu():
    print('Перенос данных Claude Desktop в другой аккаунт или организацию.')
    print('Обычный порядок: сначала 1 (копия на всякий случай), потом запустить ещё раз и выбрать 2 (сам перенос).')
    print()
    print('  1. Сохранить копию диалогов и скилов. Ничего не меняет, занимает несколько минут.')
    print('  2. Перенести диалоги и проекты из одного профиля в другой. Спросит «откуда» и «куда» и покажет план.')
    print('  3. Отменить последний перенос, если что-то пошло не так.')
    print('  4. Только посмотреть, какие профили есть на этом компьютере.')
    return {'1': 'export', '2': 'migrate', '3': 'undo', '4': 'list'}.get(ask('\nВведите номер и нажмите Enter: '))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', nargs='?', choices=['export', 'migrate', 'undo', 'list'])
    ap.add_argument('--from', dest='source')
    ap.add_argument('--to')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--yes', action='store_true')
    args = ap.parse_args()
    if not os.path.isdir(BASE):
        die(f'папка данных Claude Desktop не найдена: {BASE}. Установите Claude Desktop и войдите в него.')
    cmd = args.command or menu()
    if not cmd:
        die('неизвестный пункт меню')
    {'export': cmd_export, 'migrate': cmd_migrate, 'undo': cmd_undo, 'list': cmd_list}[cmd](args)


if __name__ == '__main__':
    main()
