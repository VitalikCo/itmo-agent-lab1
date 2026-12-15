# ITMO File Organizer

A conversational file organizer built with Python and a ReAct agent using LangGraph/LangChain. The agent examines documents by their contents, proposes a topical folder structure, moves files within the workspace, maintains a catalog with UUIDs and SHA-256 hashes, and stores/searches user-selected excerpts in Elasticsearch through MCP.

## Features

- Read, browse, search, write and safely move UTF-8 text files.
- Classify documents by content and ask for clarification when classification is ambiguous.
- Maintain a document catalog at `workspace/catalog.json` with stable `document_id` values, original/current paths, SHA-256 hashes and indexing status.
- Selectively load two Skills: `organize_files` and `index_excerpts`.
- Use an MCP server with `upsert_excerpt` and `search_excerpts` tools for Elasticsearch.
- Provide a CLI with conversation context during the current process and JSONL tracing of agent activity.
- Restrict file operations to `workspace/`; `staging/` is excluded from the collection.

## Technology stack

Python 3.12, LangChain, LangGraph, `langchain-openai`, MCP, Elasticsearch 9.6.0, Docker Compose and pytest. Exact pinned Python dependency versions are listed in `requirements.txt`.

## Quick start

Run all commands from the repository root.

### 1. Install dependencies

```bash
git clone https://github.com/VitalikCo/itmo-agent-lab1.git
cd itmo-agent-lab1

python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

In Windows PowerShell, activate the environment with:

```powershell
.venv\Scripts\Activate.ps1
```

### 2. Configure the LLM and Elasticsearch

Create a local environment file:

```bash
cp .env.example .env
```

Set the following values in `.env`:

```dotenv
LLM_BASE_URL=http://10.32.2.11:35000/v1
LLM_MODEL=qwen3.8-27b
LLM_API_KEY=YOUR_TOKEN

ELASTICSEARCH_URL=http://127.0.0.1:9200
ELASTICSEARCH_INDEX=itmo_excerpts
```

Use an OpenAI-compatible endpoint, model name and API token that are available to you. The LLM values in `.env.example` are example configuration; endpoint availability depends on your network. Do not commit `.env` or real API keys. The `.env` file is excluded through `.gitignore`.

The optional `WORKSPACE_DIR` variable sets an absolute path to the workspace. By default, the repository's `workspace/` directory is used.

### 3. Start Elasticsearch

The repository includes a `compose.yaml` file that starts a single-node Elasticsearch 9.6.0 instance. The port is published on localhost only:

```bash
docker compose up -d
docker compose ps

curl -fsS http://127.0.0.1:9200
curl -fsS 'http://127.0.0.1:9200/_cluster/health?pretty'
python -m tests.check_elasticsearch
```

The MCP server creates the `itmo_excerpts` index (or the value configured by `ELASTICSEARCH_INDEX`) on first use if it does not already exist.

> Elasticsearch security is disabled in the educational Compose configuration. Do not expose this instance to a public network without configuring authentication and network restrictions.

### 4. Prepare the workspace and start the CLI

Create the incoming-files directory for new documents:

```bash
mkdir -p workspace/input
```

Start the agent:

```bash
python -m src.agent.cli
```

The CLI starts `src/mcp_server/server.py` through MCP stdio, discovers the MCP tools, builds the LangGraph agent and writes the current graph diagram to `docs/agent_graph.mmd`.

CLI commands:

| Command | Action |
|---|---|
| `/help` | Show help |
| `/exit` or `/quit` | Exit the application |

The `/multi` command appears in the startup banner but does not currently have an implementation in the CLI.

Example requests to the agent:

```text
Show me the documents in input.
Read them and suggest a data folder structure. Do not move anything yet.

Organize the new documents in input by topic.
Do not include staging. Ask me about ambiguous classifications first.

Show me the contents of data/courses.

Register the existing file data/courses/new_search_note.md.
Its original path was input/new_search_note.md.
Title: "New Search Note"; category: courses.
Use register_document. Do not move the file.

Load the index_excerpts skill.
Index data/courses/database_indexes.md and preserve the exact source line range.

Search Elasticsearch for B-tree and show the excerpt text, file path and line range.
```

Indexing is performed only when explicitly requested. A search request alone does not authorize writing to Elasticsearch.

## Agent architecture

The agent is created by `build_agent()` in `src/agent/graph.py` using `langchain.agents.create_agent`. The factory receives the LLM, system prompt, local tools, two supporting tools and MCP tools.

The actual graph follows this pattern:

```mermaid
flowchart TD
    A([START]) --> B[model]
    B -->|tool calls| C[tools]
    C --> B
    B -->|final answer| D([END])
```

The `model` node either generates a response or issues tool calls. The `tools` node executes the requested tools and returns their observations to the model. The cycle continues until the model returns a final answer. The generated graph diagram is stored in `docs/agent_graph.mmd`.

### Conversation context

The agent uses `InMemorySaver`. A single `thread_id` is created for each CLI run, so messages are retained between turns within that process. Conversation history does not survive an application restart. Each new CLI run receives a new thread ID.

A single agent turn is limited to 25 graph steps. The current LLM configuration uses a 90-second timeout, one retry and a maximum response length of 2,048 tokens.

## Agent tools

### File-system tools

The file-system tools are implemented in `src/tools/filesystem.py`.

| Tool | Purpose |
|---|---|
| `cat(path)` | Read a UTF-8 file and return its SHA-256 hash and a truncation flag |
| `head(path, n)` | Return the first *n* lines |
| `tail(path, n)` | Return the last *n* lines |
| `grep(pattern, path, recursive, max_matches)` | Search for a literal substring and return matching paths and line numbers |
| `ls(path)` | List one directory level, including entry type and file size |
| `write(path, content, mode)` | Write UTF-8 text in `overwrite` or `append` mode |
| `move(source, destination)` | Move files from input to data or between data directories |
| `web_fetch(url)` | Fetch a public HTML or text page |

Important limits and safeguards:

- Local file size is limited to 1 MiB; tool text output is limited to 12,000 characters.
- `head` and `tail` accept values of *n* from 1 to 10,000.
- `grep` searches for a literal substring, not a regular expression, and limits the number of returned matches.
- Paths are checked after symlink resolution. Path traversal and symlinks that escape the workspace are blocked.
- `move` accepts a source in `input/` or `data/` and a destination in `data/`. It does not overwrite an existing destination file.
- `staging/` is reserved and excluded from file operations.
- `web_fetch` accepts HTTP(S) URLs pointing to public network addresses, manually validates redirects (up to five), uses explicit timeouts and limits downloads to 512 KiB. HTML is stripped of `script`, `style` and `noscript` content.

### Catalog and Skills tools

In addition to the file-system tools, the agent receives:

- `register_document` – registers an existing file in `workspace/catalog.json`, computes its SHA-256 hash and assigns a UUID. Re-registering an existing document updates its record rather than creating a duplicate.
- `load_skill` – loads the full text of a Skill by name. Before a Skill is loaded, the system prompt contains only the available Skill descriptions and metadata.

Skills are located in:

- `skills/organize_files/SKILL.md` – workspace inspection, file reading and classification, moving, conflict handling, catalog registration and verification.
- `skills/index_excerpts/SKILL.md` – excerpt selection, MCP indexing, search verification and path synchronization after moves.

### Elasticsearch MCP tools

The MCP server is implemented in `src/mcp_server/server.py` and communicates over stdio. It uses the Elasticsearch Python client and exposes two tools:

| Tool | Arguments | Purpose |
|---|---|---|
| `upsert_excerpt` | `document_id`, `current_path`, `title`, `category`, `content_hash`, `start_line`, `end_line`, `text` | Validate and insert/update an excerpt |
| `search_excerpts` | `query`, `limit`, optional `document_id`, optional `category` | Search indexed excerpts with optional filters |

Before writing, the server verifies:

1. The document UUID and the presence of the document in `workspace/catalog.json`.
2. That `current_path`, title, category and SHA-256 match the catalog.
3. That the excerpt text matches the specified lines in the source file.
4. That line numbering starts at 1, `end_line` is inclusive and the excerpt is not empty.

An excerpt ID is deterministic: it is derived from `document_id`, `content_hash` and the line range. Repeating an upsert for the same document version and range updates the existing Elasticsearch record instead of creating a duplicate.

Search uses Elasticsearch `multi_match` across the `text` and `title` fields. The result limit is from 1 to 50. Search results include the excerpt text, document ID, current path, title, category, line range and content hash.

## Data formats

### Document record in `workspace/catalog.json`

The main fields of a catalog record are:

| Field | Description |
|---|---|
| `document_id` | Stable UUID for the document |
| `original_path` | Original path relative to the workspace |
| `current_path` | Current path relative to the workspace |
| `title` | Document title |
| `category` | Topic category |
| `content_hash` | SHA-256 hash of the file contents |
| `indexing_status` | Indexing status |

The catalog also stores `hash_algorithm` and, for indexed documents, an `excerpts` array with excerpt IDs and line ranges. Empty files remain in the catalog but are not indexed.

### Elasticsearch excerpt record

Each excerpt stores:

- `excerpt_id`
- `document_id`
- `current_path`
- `title`
- `category`
- `text`
- `start_line` and `end_line` (1-based, inclusive)
- `content_hash`
- `indexed_at`

The relation `excerpt.document_id → catalog.document_id` links a search result to its source document.

### Recommended indexing workflow

1. Load the `index_excerpts` Skill.
2. Read the source file and its catalog record.
3. Verify the SHA-256 hash.
4. Select a meaningful, non-empty excerpt without paraphrasing the source.
5. Specify the exact line range and call `upsert_excerpt`.
6. Confirm that MCP returns `ok: true`.
7. Run `search_excerpts` with a representative term.
8. After successful indexing, synchronize the catalog status and excerpt metadata.

When moving an indexed document, preserve its UUID, hash, excerpt text and line ranges. Update `current_path` in both the catalog and Elasticsearch.

## Testing and troubleshooting

### Automated tests

Run the test suite:

```bash
python -m pytest -v
```

The tests cover document registration, file-system tools and workspace protections, move conflicts, `web_fetch` success/HTTP error/timeout cases, and Skill loading.

### Validate the workspace and catalog

```bash
python -m scripts.validate_workspace
```

The script checks catalog entries against files in `workspace/data/`, including UUID uniqueness, SHA-256 hashes, allowed indexing statuses and unregistered files. The current sample workspace contains 12 documents, so the script expects 12 catalog records.

### Check the MCP server

```bash
python -m tests.check_mcp_server
```

This checks MCP tool discovery, writes an excerpt from `search_basics.md` and searches for it. It connects to the actual Elasticsearch instance and creates or updates an excerpt record.

### Synchronize catalog status with Elasticsearch

```bash
python -m scripts.sync_catalog_with_elasticsearch
```

The script matches Elasticsearch excerpts to catalog documents, updates the `excerpts` arrays and indexing statuses, and marks documents as `needs_sync` when their paths or hashes do not match. Before updating the catalog, it creates a backup at `workspace/catalog.json.pre_es_sync.backup`.

### Export the Elasticsearch index

```bash
mkdir -p artifacts

curl -fsS \
  -H 'Content-Type: application/json' \
  -X POST \
  'http://127.0.0.1:9200/itmo_excerpts/_search?pretty' \
  -d '{"query":{"match_all":{}},"size":100}' \
  > artifacts/itmo_excerpts.json
```

Check the number of indexed records:

```bash
curl -fsS \
  'http://127.0.0.1:9200/itmo_excerpts/_count?pretty'
```

`artifacts/itmo_excerpts.json` in the repository is an example export containing three excerpts. Re-export it after changing the index.

### Test LLM tool calling

```bash
python -m tests.check_tool_calling
```

This test calls the configured LLM and checks whether the model can invoke a tool. It requires an accessible endpoint and a valid API key.

## Repository structure

```text
itmo-agent-lab1/
├── artifacts/
│   └── itmo_excerpts.json
├── docs/
│   └── agent_graph.mmd
├── logs/
│   └── agent_trace.jsonl
├── scripts/
│   ├── repair_catalog.py
│   ├── sync_catalog_with_elasticsearch.py
│   └── validate_workspace.py
├── skills/
│   ├── organize_files/SKILL.md
│   └── index_excerpts/SKILL.md
├── src/
│   ├── agent/
│   │   ├── cli.py
│   │   ├── graph.py
│   │   ├── llm.py
│   │   └── prompt.py
│   ├── mcp_server/
│   │   └── server.py
│   └── tools/
│       ├── catalog.py
│       ├── filesystem.py
│       └── skills.py
├── test-fixtures/
│   ├── new_meeting.txt
│   └── new_search_note.md
├── tests/
│   ├── check_elasticsearch.py
│   ├── check_mcp_server.py
│   ├── check_tool_calling.py
│   ├── test_catalog_tools.py
│   ├── test_filesystem_tools.py
│   └── test_skills.py
├── workspace/
│   ├── catalog.json
│   └── data/
├── .env.example
├── compose.yaml
├── requirements.txt
└── README.md
```

The sample collection in `workspace/data/` contains 12 documents grouped into:

- `courses/` – database indexes, Python and search materials;
- `projects/` – an architecture note and a course planner;
- `meetings/` – team meeting notes and a general meeting;
- `misc/` – a collection description and an empty file.

`workspace/input/` is used for new arrivals and can be created locally during environment setup.

## Tracing and debugging

During CLI execution, events are appended to `logs/agent_trace.jsonl`. Records include timestamps, `run_id`, `thread_id`, graph node, message type, tool calls, `tool_call_id` and tool results. The graph diagram is stored in `docs/agent_graph.mmd`; the Elasticsearch export is stored in `artifacts/itmo_excerpts.json`.

Traces may contain user messages and tool results. Before publishing them, check for API keys, private data and sensitive content.

## Known limitations

- Checkpointing uses `InMemorySaver`; conversation context is available only while the CLI process is running.
- New files are discovered when the user asks the agent to rescan `input/`; there is no background watcher.
- Elasticsearch stores full-text excerpts. Embeddings, vector/hybrid retrieval and L0/L1/L2 navigation are not implemented in this version.
- The current implementation supports UTF-8 text files. PDF, OCR and image processing are out of scope.
- Moving a file does not automatically trigger indexing; indexing must be requested separately.
- `/multi` is listed in the CLI banner but is not implemented.

## Stop Elasticsearch

```bash
docker compose down
```

Elasticsearch data is stored in a Docker volume. To remove the volume and all index data as well:

```bash
docker compose down -v
```

Use the second command only when you intentionally want to delete the local Elasticsearch data.
