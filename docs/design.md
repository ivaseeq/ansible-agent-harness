# Design

## Motivation

Оператору нужен интерактивный инструмент для подготовки, проверки и запуска обычных сценариев Ansible. Составление длинных команд через SSH требует нескольких уровней экранирования и затрудняет повторный запуск и проверку результата. Проект ставит устанавливаемый MCP-сервер с типизированными инструментами поиска модулей и проверки обычных Ansible playbook на одноразовой локальной цели.

## Context

Пользователь выбрал полноценный устанавливаемый проект с интерфейсом для модели. [Исследование](research.md) сравнивает доступные инструменты и фиксирует состояние до этого решения. [Практические тесты](experiments.md) показывают поведение Runner, модулей и готового MCP.

## Goals / Non-Goals

Агенту доступны два основных действия — быстро запустить проверенную операцию и подготовить обычный Ansible playbook под задачу. Он может запросить установку совместимого окружения и зависимостей. Оператор задаёт доступные целевые контуры и утверждает производственные изменения.

## Decisions

1. **Среда.** Модель выбирает профиль из операторского каталога и явно запускает подготовку. Проверенная сборка фиксирует базовый образ Python, версии и хеши пакетов, целостность коллекций и их полный набор зависимостей. Источники задаёт оператор. MCP сверяет фактические версии внутри собранного образа и использует его ID для документации, валидации и запуска. Кеш сборки может переиспользоваться. Каждый вызов к подготовленному профилю получает временный исполнитель без сети.
2. **Авторство и исполнение.** Источник сценария — обычный Ansible YAML и его стандартная структура. Для локальной лаборатории обвязка проверяет допустимое подмножество одной файловой операции и привязывает пути к одноразовой цели. Документация `ansible-doc` и Ansible Runner берутся из выбранной среды. Runner получает свежий private_data_dir на фазу.
3. **Проверка.** Прогноз использует штатный `--check --diff`. Поддержка зависит от модулей и исходного состояния. Показ содержимого diff запрашивается явно. Пробная запись проверяет постусловие. Повторная запись для проверки идемпотентности доступна отдельным тестом.
4. **Результаты.** Ответы MCP включают идентификаторы среды и запуска, этап, rc, задачи и исход по каждому ожидаемому узлу. Пустая выборка хостов, частичный запуск и потеря связи различимы. Рабочие файлы и отчёты временные. Сохранение выполняется явным экспортом клиента или явной передачей в отдельный контур согласования. Интерактивные вызовы не создают запись в Git.
5. **Production.** Агент может запросить применение проверенной ревизии. Независимый исполнитель сверяет разрешение человека, цель, содержимое, версии и параметры до получения прав на запись. Воспроизвести отрицательные случаи на второй лабораторной цели. Отдельно описать необходимые сетевые и системные полномочия, включая изоляцию от прямого SSH-доступа агента.

6. **Поиск.** MCP отдаёт краткие совпадения из штатного индекса и загружает подробности только для указанного FQCN. Поиск и описание выполняются в той же среде, что и Runner. Отдельная регистрация инструментов для каждого модуля и интерпретатор команд для поиска не нужны. [Cloudflare](https://blog.cloudflare.com/code-mode-mcp/) · [Anthropic](https://www.anthropic.com/research/code-execution-with-mcp) · [OpenAI](https://developers.openai.com/api/docs/guides/tools-tool-search)
7. **Стек.** Рабочий процесс Runner, MCP и поиск документации остаются на Python, чтобы использовать штатный Ansible в выбранном окружении и одну цепочку сборки. Go первым рассматривается для отдельного launcher, если подтвердится проблема установки Python на хосте. Сравнение Rust, Go, Zig и TypeScript, измеренный накладной расход сценария и условия пересмотра описаны в ADR. [Решение по стеку](adr-001-mcp-stack.md) · [UX-замер](ux-benchmark.md)
8. **Аналоги по компонентам.** Для лаборатории переиспользуем Ansible CLI, Runner, stdio SDK и сборку sdist → wheel. Адаптируем компактный поиск и подготовку проверенных Docker-профилей. В проекте остаются проверка политики задач, постусловия и контракт результатов. [Сравнение и критерии проверки](adr-002-local-component-precedents.md)

## Risks / Trade-offs

Контейнерная цель подходит для файлов и команд. Операции с системными сервисами или перезагрузкой требуют соответствующего тестового хоста. Смена версий коллекций может изменить интерфейс модулей. Для повторного запуска используются зафиксированные зависимости и описание той же среды.

### Проверка инженерных решений

Для существенных решений по документации, штатному Ansible YAML, поиску, валидации, локальным испытаниям, упаковке и CI сначала сверять документацию применимой версии. Сравнивать рабочие варианты по поведению, совместимости, стоимости установки или замерам, которые могут изменить решение. Фиксировать ограничения доказательств в ADR и проверять решение и результат независимым ревью. Существенные изменения интерфейса или продуктовой цели требуют решения владельца до реализации. [Правила участия](../CONTRIBUTING.md) · [Сравнение MCP и CLI](ux-benchmark.md)

### Границы безопасного этапа

На этом этапе доступен ограниченный playbook с буквальными файловыми задачами. Одноразовая цель — дерево файлов внутри контейнера без сети. Сервис возвращает документацию установленных модулей и список версий своего образа. Отдельная SSH-цель и production-исполнитель остаются задачами проекта. Если оператор явно отправляет запрос в CI, доверенный процесс повторяет испытание и получает снимок целей для независимой подписи. Регистрация подписанного решения выполняется в этом отдельном контуре.

## Run result and history decisions

The controller uses Runner event callbacks for task and host metadata and
retains the worker's confirmation as the authoritative terminal state.
Parsing arguments with the installed Ansible CLI parser preserves aliases,
combined short options, option values, and informational commands. A second
implementation of the option grammar would need to track each supported Core
release. The parser is used for classification only. Runner invokes the actual
command with its original argument tokens. Mixed-phase reports give each phase
its own mode. [Ansible CLI reference](https://docs.ansible.com/projects/ansible-core/2.20/cli/ansible-playbook.html)

Runner can retain full event payloads, which can include task values and
console text. The controller instead observes selected outcome events, drops
Runner's event files, and persists only its projected reports. Runner's
cancellation callback lets the worker acknowledge shutdown and send receipts
after cancellation. Killing the Docker client alone would lose that
acknowledgement and any uncollected results.
[Runner 2.4.3 Python interface](https://github.com/ansible/ansible-runner/blob/2.4.3/docs/python_interface.rst)

SQLite gives separate readers access to active state while a lease held by the
launcher serializes changes. The state commits before dispatch and after
observed progress. A lease can be released by process death while a native or
remote task is still active. Recovery therefore treats abandoned execution as
unknown and requires operator reconciliation. The signed decision ledger
retains its own durable claim so an interruption between write and receipt
cannot authorize replay. [SQLite transaction semantics](https://www.sqlite.org/lang_transaction.html)
