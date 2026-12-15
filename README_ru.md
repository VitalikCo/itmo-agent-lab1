# ITMO File Organizer

Диалоговый файловый организатор на Python с ReAct-агентом LangGraph/LangChain. Агент изучает документы по содержимому, предлагает тематическую структуру, перемещает файлы внутри рабочей области, ведёт каталог с UUID и SHA-256, а выбранные пользователем выдержки сохраняет и ищет в Elasticsearch через MCP.

## Возможности

- Чтение, просмотр, поиск, запись и безопасное перемещение UTF-8-файлов.
- Классификация по содержимому; уточнение неоднозначных случаев.
- Каталог документов `workspace/catalog.json` со стабильным `document_id`, исходным и текущим путём, SHA-256 и статусом индексации.
- Skills с выборочной загрузкой: `organize_files` и `index_excerpts`.
- MCP-сервер с `upsert_excerpt` и `search_excerpts` для Elasticsearch.
- CLI с контекстом диалога в пределах текущего процесса и JSONL-трассировкой действий.
- Ограничение файловой области каталогом `workspace/`; `staging/` исключён из коллекции.

## Стек

Python 3.12, LangChain, LangGraph, `langchain-openai`, MCP, Elasticsearch 9.6.0, Docker Compose, pytest. Полные зафиксированные версии – в `requirements.txt`.

## Быстрый старт

Все команды выполнять из корня репозитория.

### 1. Установка

```bash
git clone https://github.com/VitalikCo/itmo-agent-lab1.git
cd itmo-agent-lab1

python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

PowerShell: `.venv\Scripts\Activate.ps1`.

### 2. Настройка окружения

```bash
cp .env.example .env
```

Заполнить `.env`:

```dotenv
LLM_BASE_URL=http://10.32.2.11:35000/v1
LLM_MODEL=qwen3.8-27b
LLM_API_KEY=YOUR_TOKEN

ELASTICSEARCH_URL=http://127.0.0.1:9200
ELASTICSEARCH_INDEX=itmo_excerpts
```

Укажите доступный вам OpenAI-совместимый endpoint, модель и API-токен. Значения LLM в `.env.example` – пример конфигурации; доступность endpoint зависит от сети. Не коммитьте `.env` или реальные ключи: файл исключён в `.gitignore`.

Необязательная переменная `WORKSPACE_DIR` задаёт абсолютный путь к рабочей области. По умолчанию используется `<repo>/workspace`.

### 3. Elasticsearch

`compose.yaml` поднимает однодоменный Elasticsearch 9.6.0, публикуя порт только на localhost:

```bash
docker compose up -d
docker compose ps
curl -fsS http://127.0.0.1:9200
curl -fsS 'http://127.0.0.1:9200/_cluster/health?pretty'
python -m tests.check_elasticsearch
```

Индекс `itmo_excerpts` (или значение `ELASTICSEARCH_INDEX`) создаётся MCP-сервером при первом обращении, если его ещё нет.

> В учебном compose-файле Elasticsearch security отключён. Не выставляйте этот экземпляр в публичную сеть без аутентификации и сетевых ограничений.

### 4. Workspace и CLI

Для новых документов создайте входящую папку:

```bash
mkdir -p workspace/input
python -m src.agent.cli
```

CLI сам запускает `src/mcp_server/server.py` через MCP stdio, обнаруживает MCP tools, создаёт агента и записывает актуальную схему графа в `docs/agent_graph.mmd`.

Команды: `/help`, `/exit`, `/quit`. Команда `/multi` указана в стартовом баннере, но обработчик для неё в текущем CLI не реализован.

Примеры запросов:

- «Просмотри input, прочитай документы и предложи структуру data. Пока ничего не перемещай».
- «Разбери новые файлы в input. Не трогай staging».
- «Перенеси заметку о поиске в courses/search и покажи итоговые пути».
- «Загрузи skill index_excerpts и проиндексируй data/courses/search_basics.md».
- «Найди в Elasticsearch информацию про B-tree, укажи файл и диапазон строк».

Файлы индексируются только по явному запросу пользователя; обычный поисковый запрос не разрешает запись в индекс.

## Архитектура

`src/agent/graph.py` строит агента через готовую фабрику `langchain.agents.create_agent`. Фабрика получает LLM, системный промпт, локальные tools, три служебных tools (`load_skill`, `register_document`, `update_document_catalog`) и MCP tools.

```mermaid
flowchart TD
    A([START]) --> B[model]
    B -->|tool calls| C[tools]
    C --> B
    B -->|final answer| D([END])
```

Узел `model` формирует ответ или tool calls. Узел `tools` исполняет вызванные инструменты и возвращает наблюдения модели. Цикл продолжается до финального ответа. Реальная выгрузка: `docs/agent_graph.mmd`.

### Контекст

Для диалога используется `InMemorySaver` и один `thread_id` на запуск CLI. Контекст сохраняется между репликами внутри процесса, но не переживает его перезапуск. Лимит рекурсии – 25 шагов. Параметры LLM в текущем коде: `temperature=0`, `max_tokens=2048`, `timeout=90` секунд, `max_retries=1`.

## Инструменты агента

### Восемь файловых tools (`src/tools/filesystem.py`)

| Tool | Назначение |
|---|---|
| `cat(path)` | Читает UTF-8-файл, возвращает SHA-256 и флаг усечения |
| `head(path, n)`, `tail(path, n)` | Первые/последние строки |
| `grep(pattern, path, recursive, max_matches)` | Поиск буквальной подстроки с номером строки |
| `ls(path)` | Содержимое одного уровня каталога, тип и размер |
| `write(path, content, mode)` | Запись UTF-8: `overwrite` или `append`. Изменение `workspace/catalog.json` запрещено |
| `move(source, destination)` | Перемещение из input в data или внутри data |
| `web_fetch(url)` | Загрузка публичной HTML/текстовой страницы |

Ограничения: локальный файл и текстовый вывод ограничены 1 МиБ и 12 000 символов соответственно; `head`/`tail` принимают n от 1 до 10 000; `grep` ищет буквальную подстроку и ограничивает выдачу. Пути проверяются после разрешения symlink. Выход из workspace, traversal и внешние symlink блокируются. `move` не перезаписывает существующее назначение, источник должен находиться в `input/` или `data/`, назначение – в `data/`.

`web_fetch` разрешает только HTTP(S) и публичные IP-адреса, повторно проверяет редиректы (до 5), не использует переменные proxy окружения, ограничивает загрузку 512 КиБ и имеет сетевые таймауты. HTML очищается от script/style/noscript.

### Каталог и Skills

- `register_document` регистрирует уже перемещённый документ: вычисляет SHA-256 по реальным байтам, назначает UUID, обновляет `catalog.json` атомарно и не создаёт дубль при повторной регистрации.
- `update_document_catalog` обновляет статус индексации и метаданные выдержек без перезаписи других документов.
- Обычный файловый инструмент `write` не может изменять `workspace/catalog.json`.
- `load_skill` загружает полную инструкцию выбранного Skill. При старте агенту доступны только названия и описания Skills.
- `skills/organize_files/SKILL.md` описывает осмотр, классификацию, перемещение, регистрацию и проверки.
- `skills/index_excerpts/SKILL.md` описывает выбор выдержек, MCP-индексацию, проверку поиска и синхронизацию путей.

### MCP Elasticsearch

MCP-сервер расположен в `src/mcp_server/server.py` и использует stdio.

| MCP tool | Основные аргументы | Поведение |
|---|---|---|
| `upsert_excerpt` | `document_id`, `current_path`, `title`, `category`, `content_hash`, `start_line`, `end_line`, `text` | Проверяет выдержку по исходному файлу и вставляет/обновляет запись |
| `search_excerpts` | `query`, `limit`, `document_id?`, `category?` | Полнотекстовый поиск с необязательными фильтрами |

Сервер сверяет каталог, путь, заголовок, категорию, SHA-256, диапазон и точный текст строк источника. Нумерация строк начинается с 1, `end_line` включителен. Пустые выдержки не индексируются. `excerpt_id` детерминированно зависит от `document_id`, `content_hash` и диапазона строк, поэтому повторный upsert одной версии и диапазона обновляет существующую запись.

Поиск выполняется Elasticsearch `multi_match` по полям `text` и `title`; `limit` – от 1 до 50. Возвращаются текст, `document_id`, `current_path`, `title`, `category`, диапазон строк и hash.

После успешной MCP-индексации метаданные выдержек сохраняются через `update_document_catalog`.

При перемещении ранее индексированного документа `register_document` обновляет `current_path` и устанавливает статус `needs_sync`. После обновления путей всех выдержек через MCP статус меняется на `indexed`.

## Контракты данных

### Каталог `workspace/catalog.json`

Обязательные поля каждого документа:

| Поле | Значение |
|---|---|
| `document_id` | Стабильный UUID, сохраняемый при перемещении |
| `original_path` | Первоначальный путь относительно workspace |
| `current_path` | Текущий путь относительно workspace |
| `title` | Заголовок документа |
| `category` | Категория |
| `content_hash` | SHA-256 содержимого файла |
| `indexing_status` | Статус индексации |

Каталог также хранит `hash_algorithm: sha256`; у проиндексированных документов имеется список `excerpts` с excerpt_id и диапазонами. Пустые документы остаются в каталоге и не индексируются.

### Выдержка Elasticsearch

`excerpt_id`, `document_id`, `current_path`, `title`, `category`, `text`, `start_line`, `end_line`, `content_hash`, `indexed_at`.

Связь `excerpt.document_id → catalog.document_id` позволяет вернуться от поисковой выдержки к исходному файлу.

При перемещении индексированного файла сохраняются `document_id`, `content_hash` и диапазоны, а `current_path` должен быть синхронизирован и в каталоге, и в Elasticsearch.

## Проверки

Запуск набора тестов:

```bash
python -m pytest -v
```

Отдельные проверки:

```bash
# Проверка структуры workspace, UUID, SHA-256 и каталога.
python -m scripts.validate_workspace

# Проверка MCP upsert + search на реальном Elasticsearch.
python -m tests.check_mcp_server

# Проверка подключения к Elasticsearch.
python -m tests.check_elasticsearch

# Проверка tool calling настроенной LLM.
python -m tests.check_tool_calling
```

`validate_workspace.py` сверяет каталог с файлами в `data` и в текущем виде ожидает 12 документов – количество задано в скрипте. При изменении состава коллекции обновите ожидаемое количество либо адаптируйте проверку.

`check_mcp_server` выполняет реальную запись/обновление и поиск в Elasticsearch. `check_tool_calling` отправляет запрос настроенной LLM. Эти smoke checks требуют доступных сервисов и корректного `.env`.

Синхронизация каталога с Elasticsearch:

```bash
python -m scripts.sync_catalog_with_elasticsearch
```

Перед изменением каталога скрипт создаёт резервную копию `workspace/catalog.json.pre_es_sync.backup`, обновляет массивы выдержек и статусы, отмечая несоответствия метаданных как `needs_sync`.

Экспорт документов индекса:

```bash
mkdir -p artifacts
curl -fsS -H 'Content-Type: application/json' \
  -X POST 'http://127.0.0.1:9200/itmo_excerpts/_search?pretty' \
  -d '{"query":{"match_all":{}},"size":100}' \
  > artifacts/itmo_excerpts.json
```

Счётчик документов:

```bash
curl -fsS 'http://127.0.0.1:9200/itmo_excerpts/_count?pretty'
```

## Структура репозитория

```text
.
├── artifacts/                 # Экспорт Elasticsearch
├── docs/agent_graph.mmd       # Диаграмма LangGraph
├── logs/agent_trace.jsonl     # Трасса диалогов и tool calls
├── scripts/                   # Проверка/синхронизация каталога
├── skills/
│   ├── organize_files/SKILL.md
│   └── index_excerpts/SKILL.md
├── src/
│   ├── agent/                 # CLI, граф, LLM, prompt
│   ├── mcp_server/            # MCP tools Elasticsearch
│   └── tools/                 # Файловые tools, каталог, Skills
├── test-fixtures/             # Два файла для проверки пополнения
├── tests/                     # Unit- и smoke-тесты
├── workspace/
│   ├── catalog.json
│   └── data/                  # Организованная коллекция
├── .env.example
├── compose.yaml
├── requirements.txt
└── README.md
```

В тестовой коллекции документы распределены по `courses/`, `projects/`, `meetings/` и `misc/`. Два дополнительных файла для сценария пополнения лежат в `test-fixtures/`; для демонстрации их нужно вручную скопировать в `workspace/input/` во время работающего CLI и попросить агента разобрать новые поступления.

## Трассировка

CLI дописывает события в `logs/agent_trace.jsonl`: timestamp, run_id, thread_id, узел графа, тип сообщения, tool calls, tool_call_id и результаты инструментов. Схема графа – `docs/agent_graph.mmd`, выгрузка индекса – `artifacts/itmo_excerpts.json`.

Trace содержит пользовательские реплики и результаты инструментов. Перед публикацией проверьте его на токены, приватные данные и чувствительное содержимое.

## Известные ограничения

- `InMemorySaver` не сохраняет диалог после завершения процесса.
- Новые документы обнаруживаются по запросу пользователя; фонового watcher нет.
- Elasticsearch хранит полнотекстовые выдержки; embeddings, векторный/гибридный retrieval и L0/L1/L2 не реализованы.
- Поддерживаются UTF-8 текстовые файлы; PDF/OCR/изображения не входят в текущую реализацию.
- Индексация не выполняется автоматически при перемещении; её нужно запросить отдельно.
- `/multi` отображается в баннере CLI, но не реализован.

## Остановка

```bash
docker compose down
```

Данные сохраняются в Docker volume. Для удаления данных индекса вместе с volume:

```bash
docker compose down -v
```

Последняя команда необратимо удаляет локальные данные Elasticsearch.
