# Лабораторный протокол, 9 декабря 2026 года

## Среда и задача

Контроллер и цель — два одноразовых Linux-контейнера в сети Docker с `--internal`, без опубликованных портов. Исполнитель подключался к цели по OpenSSH с одноразовым ключом как пользователь `lab` без sudo. Ключ хоста внесён в `known_hosts` из контейнера цели. Рабочая копия скопирована в контейнер контроллера без пользовательского HOME и Docker socket. Debian 13 arm64, Python 3.13.18, ansible-core 2.20.12, ansible-runner 2.4.3, ansible-lint 26.11.1. Испытание development MCP использовало Node 24 и npm-пакет `@ansible/ansible-mcp-server@26.6.0`.

Агент составил следующий `site.yml`. Кавычки, обратный слеш и знак доллара входят в ожидаемые байты.

```yaml
---
- name: Deploy lab message
  hosts: target
  gather_facts: false
  tasks:
    - name: Install message
      ansible.builtin.copy:
        dest: /tmp/harness-message
        content: |
          owner="ops" price=$5 path=C:\staging
        mode: "0640"
```

SHA-256 файла с завершающим переводом строки — `d23edad3b4c71d7dcf1f7994418b2c1c2940ba1132ec26ec81bff8c12d222cb4`. Ошибочную версию `bad.yml` получили заменой ключа `dest` на `detx`.

Сохранены выбранные поля событий, результаты независимых проверок и отрицательные контроли. [Результаты в JSON](observations.json)

## Что произошло

| Опыт | Наблюдение |
|---|---|
| `ansible-doc -j ansible.builtin.copy` в том же образе | Есть `dest` типа `path` с `required: true`, `content` типа `str`, `mode` типа `raw`. Ключа `detx` нет |
| `ansible-playbook --syntax-check` для bad.yml | rc=0 |
| `ansible-lint --offline --strict -f json bad.yml` | rc=0, JSON `[]`. Перенос файла в `playbooks/` и явное включение `args` в конфигурации пропуск сохранили |
| Контрольная ошибка в другом модуле | Для `ansible.builtin.file` с `path_typo` вместо `path` та же явная конфигурация lint вернула `args[module]`, указала строку и отсутствие обязательного `path` |
| Запуск ошибочного copy через Runner | rc=2, `runner_on_failed`, host=lab, task=Install message, сообщение `dest is required`. На цели файл отсутствовал |
| Исправленный copy в режиме `--check --diff` | rc=0, прогноз changed=1, на цели файл отсутствовал |
| Реальное применение по SSH | rc=0, changed=1. Отдельная SSH-проверка прочла строку целиком и режим 640 |
| Повтор на той же цели | rc=0, changed=0. SSH-проверка подтвердила прежнее содержимое и режим |

Сведения об изменении взяты из реальных `runner_on_ok` и `playbook_on_stats`. Для пустой карты `changed` итог равен нулю **для обработанного** хоста. Для быстрой диагностики проверили `ansible.builtin.stat` на том же файле. На существующей группе получены `{"host":"lab","mode":"0640","exists":true,"changed":false}` и rc=0. При опечатке в группе тот же сценарий также вернул rc=0, но `processed={}` и результатов по хостам не было. Сравнение ожидаемых целей с обработанными отличает успешную проверку от пустого запуска. В опыте использовался тот же тестовый пользователь, разделение прав чтения и записи остаётся критерием интеграции.

Ещё один запуск проверял непосредственно экранирование. `command.argv` передал программе `/usr/bin/printf` один аргумент с пробелом, кавычками, точкой с запятой, `$HOME` и обратным слешем. С `expand_argument_vars: false` полученная строка совпала с исходной побайтно для этого ASCII-примера, rc=0. Для этой операции не потребовался shell на целевом узле.

### Повторить фазы Runner

Нужны одноразовая цель с Python и рабочий SSH под непривилегированным пользователем, проверенный ключ хоста, исходно отсутствующий целевой файл, каталоги `project` с двумя playbook выше и `inventory` с записью группы `target`. В опыте строка узла была `lab ansible_host=target ansible_user=lab ansible_python_interpreter=/usr/local/bin/python3`. В окружении контроллера установить три указанные выше версии Python-пакетов. Из каталога, содержащего `project/` и `inventory/`, выполнить:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import ansible_runner

cases = [("bad.yml", ""), ("site.yml", "--check --diff"),
         ("site.yml", ""), ("site.yml", "")]
for playbook, flags in cases:
    with TemporaryDirectory() as work:
        for folder in ("project", "inventory"):
            shutil.copytree(folder, Path(work) / folder)
        r = ansible_runner.run(private_data_dir=work, playbook=playbook,
                               cmdline=flags, quiet=True)
        print(r.status, r.rc, r.stats)
        for event in r.events:
            if event["event"] in {"runner_on_ok", "runner_on_failed"}:
                data = event["event_data"]
                print(data["host"], data["task"], data["res"].get("changed"),
                      data["res"].get("msg"))
        subprocess.run(["ssh", "lab@target",
                        "if test -e /tmp/harness-message; then "
                        "stat -c %a /tmp/harness-message && cat /tmp/harness-message; "
                        "else echo ABSENT; fi"], check=True)
```

### Почему каждому запуску нужен новый рабочий каталог

В первом опыте все четыре вызова `ansible_runner.run` использовали один `private_data_dir`, но разные `ident`. После прогноза оба вызова с `cmdline=""` завершились с rc=0 и changed=1, а на хосте файл отсутствовал. В `artifacts/<ident>/command` обе команды содержали `--check --diff`, в `env/cmdline` остались предыдущие флаги. При повторе в свежих каталогах получились измерения из таблицы. Новый `ident` меняет каталог результатов, но входные файлы Runner лежат отдельно. [Формат входов Runner](https://docs.ansible.com/projects/runner/en/latest/intro/#env-cmdline) · [Исходник версии 2.4.3](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/utils/__init__.py)

### Что проверили у готового MCP

В отдельном контейнере без сети вызваны stdio `initialize`, `tools/list`, `tools/call`. Среди 10 инструментов были `ansible_lint`, `ansible_navigator` и `create_ansible_projects`. Вызов `ansible_lint` с `{"filePath":"/work/project/bad.yml","fix":false}` вернул текстовый успешный ответ без замечаний. Поля task/host/error и неизвестный ключ он для этого случая не вернул. В первом образе вызов Navigator сообщил об отсутствующей программе ansible-navigator через MCP `isError: true`. Затем в отдельный образ установили Navigator 26.11.1 с зависимостями сборки для arm64. Повторили вызов `ansible_navigator` для `site.yml` с локальным inventory внутри одноразового контейнера, `disableExecutionEnvironment=true`. Файл появился с ожидаемым содержимым и правами 640. Ответ MCP содержал текстовый play recap в `content[0].text`, включая changed=1. У испытанного ответа не было `structuredContent`. [Инструменты development MCP](https://docs.ansible.com/projects/vscode-ansible/mcp/)

Пределы статического анализа описаны в документации lint. Случай из issue #3128 относится к ложному срабатыванию на Jinja, закрыт исправлением в марте 2023 года. В нашем опыте наблюдался пропуск ошибки в другой версии и другом модуле. [Документация args](https://docs.ansible.com/projects/lint/rules/args/) · [Первичный отчёт и исправление](https://github.com/ansible/ansible-lint/issues/3128)

### Контроль согласованных байтов

На отдельной локальной цели без сети использовались тот же `site.yml`, одноузловой inventory с `ansible_connection=local` и файл параметров `{}`. Тестовая пара Ed25519 подписывала список SHA-256 этих трёх файлов. Внутрь исполнителя передавались открытый ключ, контрольные суммы и тестовая подпись. Перед `ansible-playbook -i inventory -e @vars.json site.yml` проверялись подпись списка (`ssh-keygen -Y verify`) и фактические файлы (`sha256sum --check --strict`).

| Вход | rc проверки/запуска | Файл на новой цели |
|---|---:|---|
| Подпись отсутствует | 255 | Отсутствует |
| К playbook дописан комментарий | 1 | Отсутствует |
| Изменены только переменные | 1 | Отсутствует |
| Изменён только inventory | 1 | Отсутствует |
| Исходный комплект и подпись | 0 | Ожидаемая строка, режим 640 |

Тестовая подпись создавалась программно. Опыт проверяет целостность трёх входов. Независимая личность утверждающего, TTL, защита от повторов, фактические права CI, применение при дрейфе и восстановление после сбоя остаются интеграционными критериями приёмки. AAP, AWX, Jenkins, Semaphore и Molecule оценивались по документации. Реальные production-хосты в испытаниях не участвовали.
