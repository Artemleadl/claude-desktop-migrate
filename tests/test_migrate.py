#!/usr/bin/env python3
"""Автотест claude-migrate.py на искусственных данных. Запуск: python3 tests/test_migrate.py
Настоящие данные Claude Desktop не трогает: всё происходит во временной папке."""
import hashlib, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'claude-migrate.py')
A1, O1 = '11111111-1111-4111-8111-111111111111', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
A2, O2 = '22222222-2222-4222-8222-222222222222', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'


def w(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(d if isinstance(d, str) else json.dumps(d, ensure_ascii=False))


def snapshot(root):
    out = {}
    for r, ds, fs in os.walk(root):
        for d in ds:
            out[os.path.relpath(os.path.join(r, d), root) + '/'] = 'dir'
        for f in fs:
            p = os.path.join(r, f)
            out[os.path.relpath(p, root)] = hashlib.md5(open(p, 'rb').read()).hexdigest()
    return out


def build(T):
    B, C = T + '/desk', T + '/cli'
    w(f'{B}/claude-code-sessions/{A1}/{O1}/local_c1.json', {'sessionId': 'local_c1', 'cliSessionId': 'h1', 'title': 'С историей',
      'transcriptUnavailable': True, 'bridgeSessionIds': ['x'], 'priorErrorMark': {}, 'lastActivityAt': 2})
    w(f'{B}/claude-code-sessions/{A1}/{O1}/local_c2.json', {'sessionId': 'local_c2', 'cliSessionId': 'nohist', 'title': 'Без истории',
      'transcriptUnavailable': True, 'lastActivityAt': 1})
    w(f'{C}/projects/-some-proj/h1.jsonl', '{"type":"user"}\n')
    cw = f'{B}/local-agent-mode-sessions/{A1}/{O1}'
    w(f'{cw}/local_w1.json', {'sessionId': 'local_w1', 'title': 'Ковёрк', 'cwd': f'{cw}/local_w1'})
    w(f'{cw}/local_w1/.claude/projects/-x-{A1}-{O1}-local-w1/t.jsonl', json.dumps({'cwd': f'{cw}/local_w1'}) + '\n')
    w(f'{cw}/local_w1/audit.jsonl', '{"a":1}\n')
    w(f'{cw}/local_w1/outputs/report.bin', 'двоичный файл с номером ' + O1)
    w(f'{cw}/spaces.json', {'spaces': [{'id': 's1', 'name': 'Проект', 'folders': [], 'migration': {'stage': 'complete'}}]})
    w(f'{cw}/spaces/s1/memory/MEMORY.md', 'память')
    w(f'{B}/claude-code-sessions/{A2}/{O2}/local_own.json', {'sessionId': 'local_own', 'title': 'Свой диалог', 'lastActivityAt': 9})
    w(f'{B}/local-agent-mode-sessions/{A2}/{O2}/spaces.json', {'spaces': [{'id': 's9', 'name': 'Чужой'}]})
    w(f'{B}/local-agent-mode-sessions/skills-plugin/{O1}/{A1}/sk/SKILL.md', '---\ndescription: тест\n---\n')
    return B, C


def main():
    T = tempfile.mkdtemp(prefix='claude-migrate-test-')
    B, C = build(T)
    env = dict(os.environ, CLAUDE_DESKTOP_DIR=B, CLAUDE_CONFIG_DIR=C, CLAUDE_EXPORT_DIR=T + '/out', CLAUDE_MIGRATE_SKIP_RUNNING_CHECK='1')

    def run(*a, inp=None, ok=True):
        r = subprocess.run([sys.executable, SCRIPT, *a], env=env, input=inp, capture_output=True, text=True)
        if ok and r.returncode != 0:
            raise AssertionError(f'{a}: код {r.returncode}\n{r.stdout}\n{r.stderr}')
        return r
    n = 0

    def check(cond, name):
        nonlocal n
        if not cond:
            raise AssertionError('НЕ ПРОШЛО: ' + name)
        n += 1
        print('  ok', name)
    src_code, src_cw = f'{B}/claude-code-sessions/{A1}/{O1}', f'{B}/local-agent-mode-sessions/{A1}/{O1}'
    dst_code, dst_cw = f'{B}/claude-code-sessions/{A2}/{O2}', f'{B}/local-agent-mode-sessions/{A2}/{O2}'
    before_all, before_src = snapshot(B), (snapshot(src_code), snapshot(src_cw))

    print('1. dry-run ничего не меняет')
    run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--dry-run')
    check(snapshot(B) == before_all, 'после --dry-run файлы те же')

    print('2. перенос через меню между разными аккаунтами')
    r = run(inp='2\n2\n1\ny\n')
    check('Code перенесено 2 (с историей 1), Cowork 1' in r.stdout, 'итог: 2 Code, 1 Cowork')
    c1, c2 = json.load(open(f'{dst_code}/local_c1.json')), json.load(open(f'{dst_code}/local_c2.json'))
    check(c1['transcriptUnavailable'] is False and 'bridgeSessionIds' not in c1 and 'priorErrorMark' not in c1, 'у диалога с историей пометки сняты')
    check(c2['transcriptUnavailable'] is True, 'у диалога без истории пометка осталась')
    wj = json.load(open(f'{dst_cw}/local_w1.json'))
    check(A2 in wj['cwd'] and O2 in wj['cwd'] and A1 not in wj['cwd'] and O1 not in wj['cwd'], 'путь в описании Cowork ведёт в цель')
    tp = f'{dst_cw}/local_w1/.claude/projects/-x-{A2}-{O2}-local-w1/t.jsonl'
    check(os.path.exists(tp) and O1 not in open(tp).read() and A1 not in open(tp).read(), 'папка и файл истории Cowork переименованы и исправлены')
    check(open(f'{dst_cw}/local_w1/outputs/report.bin').read().endswith(O1), 'файлы не json/jsonl скопированы без изменений')
    sp = json.load(open(f'{dst_cw}/spaces.json'))
    check([s['id'] for s in sp['spaces']] == ['s9', 's1'] and 'migration' not in sp['spaces'][1], 'проект добавлен к существующим в цели')
    check(open(f'{dst_cw}/spaces/s1/memory/MEMORY.md').read() == 'память', 'память проекта скопирована')
    check((snapshot(src_code), snapshot(src_cw)) == before_src, 'источник не изменён')
    check(json.load(open(f'{dst_code}/local_own.json'))['title'] == 'Свой диалог', 'свой диалог цели не тронут')

    print('3. повторный запуск не создаёт дублей')
    after1 = snapshot(B)
    r = run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
    check('Code перенесено 0 (с историей 0), Cowork 0' in r.stdout and snapshot(B) == after1, 'второй запуск ничего не меняет')

    print('4. отмена не трогает то, что появилось в цели после переноса')
    sp = json.load(open(f'{dst_cw}/spaces.json'))
    sp['spaces'].append({'id': 'new', 'name': 'Создан после переноса'})
    w(f'{dst_cw}/spaces.json', sp)
    w(f'{dst_code}/local_later.json', {'sessionId': 'local_later', 'title': 'Создан после переноса'})
    run('undo', '--yes')
    check([s['id'] for s in json.load(open(f'{dst_cw}/spaces.json'))['spaces']] == ['s9', 'new'], 'из списка проектов убран только перенесённый')
    check(os.path.exists(f'{dst_code}/local_later.json') and os.path.exists(f'{dst_code}/local_own.json'), 'диалоги, созданные не переносом, остались')
    check(not os.path.exists(f'{dst_code}/local_c1.json') and not os.path.exists(f'{dst_cw}/local_w1') and not os.path.exists(f'{dst_cw}/spaces/s1'), 'перенесённое удалено')
    check((snapshot(src_code), snapshot(src_cw)) == before_src, 'источник не изменён после отмены')

    print('5. чистая отмена возвращает исходное состояние байт в байт')
    os.remove(f'{dst_code}/local_later.json')
    w(f'{dst_cw}/spaces.json', {'spaces': [{'id': 's9', 'name': 'Чужой'}]})
    base = snapshot(B)
    run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
    check(snapshot(B) != base, 'перенос что-то создал')
    run('undo', '--yes')
    check(snapshot(B) == base, 'после отмены файлы и папки совпали с исходными')

    print('6. оборванная копия не считается готовой')
    os.makedirs(f'{dst_cw}/local_w1.partial/мусор')
    r = run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
    check(os.path.exists(tp) and not os.path.exists(f'{dst_cw}/local_w1.partial'), 'остаток прерванной копии заменён полной копией')
    man = json.load(open(T + '/out/work/migration-manifest.json'))
    check(any(p.endswith('local_w1') for p in man['created']) and man.get('spaces_added', {}).get('ids') == ['s1'], 'манифест содержит созданное')
    run('undo', '--yes')
    check(snapshot(B) == base, 'отмена после этого снова чистая')

    print('7. защита от неверного выбора')
    r = run('migrate', '--from', 'aaaaaaaa', '--to', 'aaaaaaaa', '--yes', ok=False)
    check(r.returncode != 0 and 'совпадают' in r.stderr + r.stdout, 'одинаковые источник и цель отклонены')
    r = run('migrate', '--yes', ok=False)
    check(r.returncode != 0, '--yes без --from и --to отклонён')
    r = run('migrate', '--from', '9', '--to', '1', '--dry-run', ok=False)
    check(r.returncode != 0 and 'нет профиля с номером 9' in r.stderr + r.stdout, 'номер вне списка отклонён')

    print('8. копия')
    run('export', '--yes')
    out = os.listdir(T + '/out')
    check(any(x.startswith('claude-dialogs-') and x.endswith('.tar.gz') for x in out) and 'skills.txt' in out, 'архивы и список скилов созданы')
    check(snapshot(B) == base, 'копия не меняет данные Desktop')

    def two_runs(label):
        # перенос, в источнике появился второй проект, сразу второй перенос, отмена
        src_sp = open(f'{src_cw}/spaces.json', encoding='utf-8').read()
        start = snapshot(B)
        run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
        w(f'{src_cw}/spaces.json', {'spaces': [{'id': 's1', 'name': 'Проект', 'folders': []}, {'id': 's2', 'name': 'Второй'}]})
        w(f'{src_cw}/spaces/s2/memory/MEMORY.md', 'память 2')
        w(f'{src_code}/local_c3.json', {'sessionId': 'local_c3', 'cliSessionId': 'nohist3', 'title': 'Третий', 'lastActivityAt': 3})
        run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
        ids = [x['id'] for x in json.load(open(f'{dst_cw}/spaces.json'))['spaces']]
        check('s1' in ids and 's2' in ids and os.path.exists(f'{dst_code}/local_c3.json'), label + ': второй перенос добавил новый проект и диалог')
        r = run('undo', '--yes')
        check('Traceback' not in r.stderr, label + ': отмена прошла без ошибки')
        shutil.rmtree(f'{src_cw}/spaces/s2')
        os.remove(f'{src_code}/local_c3.json')
        with open(f'{src_cw}/spaces.json', 'w', encoding='utf-8') as f:
            f.write(src_sp)
        check(snapshot(B) == start, label + ': после отмены двух переносов всё как до них')

    print('9. два переноса подряд и отмена, в цели уже есть список проектов')
    two_runs('список был')

    print('10. два переноса подряд и отмена, в цели списка проектов не было')
    os.remove(f'{dst_cw}/spaces.json')
    two_runs('списка не было')
    check(not os.path.exists(f'{dst_cw}/spaces.json'), 'созданный переносом список проектов удалён')

    def user_between(label, had_file):
        # перенос, пользователь создаёт свой проект в цели, в источнике новый проект, второй перенос, отмена
        src_sp = open(f'{src_cw}/spaces.json', encoding='utf-8').read()
        run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
        cur = json.load(open(f'{dst_cw}/spaces.json'))
        cur['spaces'].append({'id': 'USER', 'name': 'Проект пользователя'})
        w(f'{dst_cw}/spaces.json', cur)
        w(f'{src_cw}/spaces.json', {'spaces': [{'id': 's1', 'name': 'Проект', 'folders': []}, {'id': 's2', 'name': 'Второй'}]})
        run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
        run('undo', '--yes')
        with open(f'{src_cw}/spaces.json', 'w', encoding='utf-8') as f:
            f.write(src_sp)
        got = [x['id'] for x in json.load(open(f'{dst_cw}/spaces.json'))['spaces']] if os.path.exists(f'{dst_cw}/spaces.json') else None
        check(got == (['s9', 'USER'] if had_file else ['USER']), label + ': проект пользователя пережил отмену, перенесённые убраны')

    print('10а. между двумя переносами пользователь создал свой проект в цели')
    user_between('списка не было', False)
    os.remove(f'{dst_cw}/spaces.json')
    w(f'{dst_cw}/spaces.json', {'spaces': [{'id': 's9', 'name': 'Чужой'}]})
    user_between('список был', True)
    w(f'{dst_cw}/spaces.json', {'spaces': [{'id': 's9', 'name': 'Чужой'}]})

    print('10б. сбой между записью списка проектов и отметкой в списке созданного')
    run('migrate', '--from', 'aaaaaaaa', '--to', 'bbbbbbbb', '--yes')
    mp = T + '/out/work/migration-manifest.json'
    man = json.load(open(mp))
    man['spaces_added']['written_md5'] = None
    w(mp, man)
    cur = json.load(open(f'{dst_cw}/spaces.json'))
    cur['spaces'].append({'id': 'USER', 'name': 'Проект пользователя'})
    w(f'{dst_cw}/spaces.json', cur)
    run('undo', '--yes')
    check([x['id'] for x in json.load(open(f'{dst_cw}/spaces.json'))['spaces']] == ['s9', 'USER'], 'без отметки отмена убирает только перенесённые проекты')
    w(f'{dst_cw}/spaces.json', {'spaces': [{'id': 's9', 'name': 'Чужой'}]})

    print('11. отмена не удаляет пустую папку профиля, которая была до переноса')
    A3, O3 = A2, 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
    os.makedirs(f'{B}/claude-code-sessions/{A3}/{O3}')
    start = snapshot(B)
    run('migrate', '--from', 'aaaaaaaa', '--to', 'cccccccc', '--yes')
    check(os.path.exists(f'{B}/claude-code-sessions/{A3}/{O3}/local_c1.json') and os.path.isdir(f'{B}/local-agent-mode-sessions/{A3}/{O3}/local_w1'), 'перенос в пустой профиль выполнен')
    run('undo', '--yes')
    check(os.path.isdir(f'{B}/claude-code-sessions/{A3}/{O3}'), 'пустая папка профиля осталась')
    check(snapshot(B) == start, 'файлы и папки, включая пустые, совпали с исходными')
    left = [x for x in os.listdir(T + '/out/work') if x.endswith(('.tmp', '.partial'))]
    check(not left, 'в рабочей папке нет временных остатков')
    shutil.rmtree(T)
    print(f'\nВСЕ ПРОВЕРКИ ПРОШЛИ: {n}')


if __name__ == '__main__':
    main()
