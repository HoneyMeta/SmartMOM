# AI features

SmartMOM's AI features are part of the open-source code. They use an OpenAI-compatible model endpoint that you
configure. SmartMOM ships with no model endpoint, model name or key: until base URL, model and key are all configured,
no model is called and the AI features use their rule-based versions. In addition, every AI feature is **off by
default** until an administrator turns it on. Everything else in SmartMOM works without a model.

## 1. Configure a model

SmartMOM calls `POST <base_url>/chat/completions` in the OpenAI format, with `tools` (function calling) for the
assistant and agents. Any service or self-hosted server with that API works, for example a hosted provider, vLLM,
Ollama (`http://host:11434/v1`) or LM Studio. Use a model that supports tool calling.

Configure all three values (base URL, model, key); the model counts as configured only when all three are set.
Sources, in increasing order of precedence:

1. `config/llm.local.json` (copy `config/llm.example.json`; the file is git-ignored):

   ```json
   {"base_url": "https://api.example.com/v1", "model": "your-model", "api_key": "..."}
   ```

2. environment variables `MOM_LLM_BASE_URL`, `MOM_LLM_MODEL`, `MOM_LLM_API_KEY` (the old names `MES_LLM_*` still
   work; the new name wins when both are set).

With Docker, put the variables in `.env` next to `docker-compose.yml` (see `docker/env.example`); they are passed to
the `mom` container. Never commit keys.

`GET /api/ai/status` reports whether a model is configured (`configured`), the model and base URL, and the current
run mode. Check the connection from the command line (needs data in the database):

```bash
python tests/llm_check.py "Which machine produced the fewest parts today?"
```

## 2. Turn features on

**System → AI features** (administrators): a master switch, one switch per feature and a daily limit. Stored in the
`setting` table (key `ai_switches`); API `GET/PUT /api/ai/switches`.

The master switch is off on a new installation. Features come in three kinds:

- **On demand**: the model is called only when someone clicks or asks. On by default once the master switch is on.
- **Background / scheduled**: the model is called on a schedule even when nobody uses the system. Off by default; the
  page marks them "runs in the background and keeps using quota". A model call from a background loop is refused unless
  its background feature is on.
- **No LLM**: local computation or an external interface; the switch only enables the feature.

| Key | Kind | Feature |
|---|---|---|
| `ask` | on demand | AI assistant panel, ask-data page, "Ask AI" buttons, equipment anomaly explanations, AI drafting of 8D reports |
| `daily` | on demand | AI commentary when someone clicks "Generate daily report" |
| `kb` | on demand | knowledge-base and SOP question answering |
| `agents` | on demand | agent editor, debug runs, agents called from the chat, approval of agent actions |
| `backtrace` | on demand | AI interpretation on the defect back-tracing page (the statistics work without AI) |
| `coplan` | on demand | AI suggestions for casting–machining co-scheduling (the scheduling itself works without AI) |
| `onboard` | on demand | onboarding assist: column mapping, tag meaning/unit/equipment/role drafts, tags from PLC programs |
| `impl` | on demand | import assist: suggests which field a customer's spreadsheet column maps to |
| `cycle` | on demand | AI explanations in action-level cycle analysis, cycle drift watch |
| `skills` | on demand | save a question as a skill, change its parameters, run it manually |
| `quality_plus` | on demand | quality assistant: PFMEA item drafts from defect history, complaint impact, reaction plans |
| `erp` | on demand | ERP assistant: explains MRP suggestions, finds orders at risk, drafts purchase orders |
| `watch` | background | AI watch: checks quality, equipment, schedule and material every minute and drafts actions |
| `automation` | background | one-sentence automation rules; agents running on events, schedules and webhooks (also needs `agents`) |
| `daily_auto` | background | the scheduled daily report (Reports → Production daily report) with AI commentary |
| `skills_schedule` | background | AI conclusions of scheduled skill runs |
| `bg_jobs` | background | other scheduled jobs: AI notes for predictive maintenance, master-data checks, outsourcing, planning and purchasing analysis |
| `tool_wear` | no LLM | tool-wear estimation from spindle load (off: tool life by count only) |
| `charge_opt` | no LLM | least-cost charge optimization for melting |
| `mcp` | no LLM | MCP endpoint for external AI tools (`/mcp`); off by default |

When a feature is off, its API returns HTTP 403 with `{"code": "ai_disabled", "feature": "<key>"}`, the menu entry is
greyed out and the status bar shows that AI is off.

Upgrading from 1.0.0: background features that were on are switched off once (the stored settings carry no cost-policy
marker yet); turn them on again on this page if you want them. The scheduled daily report now needs `daily_auto` for
its AI commentary and scheduled skills need `skills_schedule`; without them they run rule-based.

### Daily limit and usage

Every model call goes through one place (`smartmom/services/ai.py`, `_send`), which checks the background switches and
the daily limit and counts the call. The limit is a number of calls and a number of tokens per day (default 300 calls /
400,000 tokens, `usage.total_tokens` of the model response). When either is reached, further calls are refused with a
message that says so, AI features fall back to their rule-based versions, and administrators get one inbox notice for
that day. The counters reset the next day. The page shows today's calls and tokens, the split by feature and the number
of refused calls; `GET /api/ai/usage?days=14` returns today's usage and the last days (table `ai_usage`).

### Run modes

On the same page you choose how AI calls are answered:

- **Live:** calls the configured model.
- **Demo:** replays recorded answers and makes no model calls (no tokens). In the assistant, a question without a
  recording is answered "not recorded" with the recorded questions as suggestions; other features get their rule-based
  answer. Recordings are in `smartmom/fixtures/ai_demo/<feature>.json`; `MOM_AI_FIXTURES` points to another
  directory.
- **Record demo:** calls the model and records the answers for demo mode.

Without a configured model (base URL, model and key), or with the master switch off, all calls fall back to the
rule-based versions. `GET /api/ai/switches` reports the mode as `off`, `live`, `demo` or `record`.

## 3. What the features do

### Assistant panel

On every page, on the right edge. Each message carries the current page, the selected record and any elements you
added with **Ctrl+click** (or the right-click menu: ask AI, explain this number, why did it change, trace, report).

- Answers come from tools: read-only SQL and business queries, run with the user's permissions and data scope.
  Numbers in an answer must come from a query result.
- The assistant can take you to the relevant page. Questions like "where is the units page" are answered from the menu
  with links, without calling the model, also when the AI master switch is off.
- Writes are drafts: create, change or run an action on any record the pages can edit, or a batch of up to 50. The draft
  shows the values before and after and runs only when someone with the permission approves it, with that person's
  permissions and through the same checks as the pages. If the record changed in the meantime, the draft is refused.
  Repair orders, NCR or 8D, andon calls, material requests and schedule proposals have their own draft forms.
- Attachments (paper clip): Excel, CSV, Word, PDF, text and images, up to 15 MB per file (images
  8 MB) and 20 per conversation. The model sees one summary line per file and reads rows when it needs them. To import
  a table, the assistant maps the columns, checks every row without writing, and drafts the import; approving it writes
  all rows in one transaction. Files are kept in `assistant_files/` in the data directory and deleted with the
  conversation. Old `.xls` files need `pip install xlrd`.
- Conversations are stored per user, with the records they touched, so a follow-up such as "set the customers just
  imported to cash" changes exactly those records.

### Agents

**Intelligence → Agents**: flows that look at data, decide, draft, wait for approval and act.

- Triggers: chat, manual or form, schedule (cron or per shift), events (andon, machine state change, OEE below
  threshold, NCR, material below safety stock, work-order delay, machine alarm) and webhooks.
- Nodes: data queries, knowledge-base search, read-only SQL, HTTP; model calls (agent with tools, single call,
  classification, extraction); logic (branch, loop, variables, wait, reply); human steps (approval, form); actions
  (repair order, NCR/8D draft, schedule proposal, andon, material request, notifications, report).
- Safety: high-risk write actions must follow an approval node or have "approval before execution" set, otherwise
  the agent cannot run or be published. Each agent has an allow-list of actions; published agents act with the
  publisher's permissions; each node writes at most once per run; everything is written to the audit log.
- Debug runs are dry runs by default (write actions are recorded, not executed). Event triggers are debounced, have
  a cool-down per object and a limit on concurrent runs.
- Eight templates are included (shift handover report, OEE loss analysis, andon triage, quality issue → 8D draft,
  downtime → repair order, material shortage warning, work-order delay → reschedule proposal, SOP Q&A).
- The **Approval Center** (**Approvals** in the top bar) lists pending approvals from agents, AI drafts and approval flows. Rejecting with
  a reason sends the reason back to the AI step, which revises its draft.

### MCP endpoint

External AI tools can query SmartMOM through the Model Context Protocol.

1. Turn on the master switch and **MCP data interface** (`mcp`).
2. Create a key under **System → MCP Access** (permission presets, line scope, expiry, IP allow-list; the key is
   shown once). Keys are managed under **System → API Keys**.
3. Connect:

   | Transport | Address / command | Authentication |
   |---|---|---|
   | Streamable HTTP | `POST http://<server>:8900/mcp` | header `X-API-Key: hmk_...` or `Authorization: Bearer hmk_...` |
   | stdio (on the server) | `python -m smartmom mcp --key hmk_...` (or env `MOM_API_KEY`, old names `HONEYMOM_API_KEY`, `HONEYMES_API_KEY`) | the same key |

Tools are listed only when the key has the permission: search and records, work orders, production, quality, OEE,
equipment, maintenance, energy, factory model and tags, time series (raw, rollups, latest, events), cycle analysis,
traceability, saved skills, read-only SQL, knowledge-base search. A `draft_action` tool (drafts that need approval)
is off by default. Calls are audited and rate-limited per key (setting `mcp_rate_per_min`, default 120); browser
requests are checked against `mcp_allowed_origins`. Client examples (Claude Desktop, Cursor, Dify, curl) are in
`docs/MCP接入说明.md`.

### Document search (RAG, optional)

**Intelligence → Knowledge Q&A (RAG)** answers questions from uploaded documents and shows the passages it used. The
search runs in a separate service, `rag/server.py`, on a machine with an NVIDIA GPU. Without it, the assistant and the
agents search the knowledge base by keyword, and this page shows that the service is not running.

1. Run Milvus 2.5 or later (default address `http://127.0.0.1:19530`).
2. Install PyTorch with CUDA, then `pip install -r rag/requirements.txt`.
3. Put the settings in `config/rag.local.json` (git-ignored) or in environment variables `RAG_<NAME>`:
   `milvus_uri`, `embed_model` and `rerank_model` (Hugging Face name or local folder), `paddle_url` and `paddle_token`,
   `port`. Answers use the model from `config/llm.local.json`.
4. Start `python rag/server.py` and set `MOM_RAG_URL` for SmartMOM if the service is not at `http://127.0.0.1:8960`.
   The service has no sign-in of its own: keep it on the local machine or a closed network.

Markdown and text files are read directly. PDF files and images go through the PaddleOCR-VL service at `paddle_url`,
which by default is a public cloud service; nothing is sent there until you set `paddle_token`.

## 4. Data protection

- AI features send prompts to the endpoint you configure. Prompts contain plant data: query results, page context,
  selected records, knowledge-base excerpts. Choose a provider whose terms fit your data, or run a model on your own
  hardware.
- With the optional document search service, uploaded PDF files and images go to the OCR service you configure.
- The model never gets database credentials. Queries run in SmartMOM under the user's permissions and data scope.
- Every model call ends with an instruction to answer in the user's UI language.
- Model usage can be limited by turning individual features off.
