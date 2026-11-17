# Python Cheat Sheet, learned from ApplyFirst and Agad

This is what you need to know about the Python in this project, so you can build the next one
like it. Every example is real code from this repo. Click a path to open the same line.

## 1. The big picture

ApplyFirst is two apps that share one codebase.

- **V1** is your personal job catcher. It searches onlinejobs.ph every few minutes, asks Gemini to
  write an application, and emails it to you.
- **Agad (V2)** is the same idea as a website for many users. People sign in with Google, pick
  keywords, and a background worker emails each of them from their own Gmail.

How the pieces talk, in order.

```
onlinejobs.ph  ->  sources/  (fetch and read the page)
               ->  store.py / saas/db.py  (save to SQLite, skip jobs already seen)
               ->  tailor/  (Gemini writes the message, then Python cleans it)
               ->  notify/ or saas/gmail_send.py  (send the email)

pipeline.py runs that loop for V1. saas/worker.py runs it for every Agad user.
saas/app.py is the website people click through.
```

## 2. Tech stack

| Part | What we use | Why |
|---|---|---|
| Language | Python 3.10 or newer | Simple, huge library choice |
| Web framework | FastAPI | Fast, and it checks inputs for you |
| Web server | Uvicorn | Runs FastAPI in production |
| Pages | Jinja2 templates plus plain CSS and JS | No build step, no npm |
| Database | SQLite in WAL mode | One file, no database server to run |
| Data checking | Pydantic | Turns messy AI output into strict, typed data |
| HTTP calls | httpx | Fetches job pages and calls the Gemini API |
| HTML reading | selectolax | Very fast HTML parser |
| AI | Google Gemini over plain HTTP | Writes the tailored message |
| Settings | python-dotenv plus environment variables | Secrets stay out of code |
| Encryption | cryptography (AES-256-GCM) | Locks each user's Gmail access in the database |
| Login | Google sign-in, checked with PyJWT | No passwords stored by us |
| PDF | fpdf2 | Builds the resume PDF in V1 |
| Tests | pytest | 1,354 tests |
| Hosting | Oracle Cloud free VM, systemd, Tailscale Funnel | Free, always on |

The list lives in [requirements.txt](../requirements.txt). Dev tools are in
[requirements-dev.txt](../requirements-dev.txt).

## 3. Python syntax you will see everywhere

### Type hints

Every function says what goes in and what comes out. Your editor then catches mistakes before
you run anything.

```python
# applyfirst/pipeline.py:39
def title_matches(title: str | None, words: list[str] | None) -> bool:
```

- `str | None` means "a string, or nothing". Older code writes this as `Optional[str]`.
- `list[str]` means "a list of strings".
- `-> bool` means the function gives back True or False.

Put `from __future__ import annotations` at the top of a file (most files here do), so the
hints never slow the program down.

### Dataclasses, for plain data

A dataclass is a class that only holds values. Python writes the boring parts for you.

```python
# applyfirst/models.py:28
@dataclass(slots=True)
class RawJob:
    source: str
    external_id: str
    url: str
    title: str
    employment_type: str | None = None
```

- `slots=True` makes each object smaller and stops typos like `job.titel = ...`.
- For a list default, use `field(default_factory=list)`, never `= []`. A bare `[]` is shared by
  every object. See [applyfirst/config.py:25](../applyfirst/config.py#L25).

### Pydantic models, for data you do not trust

Use Pydantic when data comes from outside, such as the AI, a form or an API. It checks every
field and fails loudly if something is wrong.

```python
# applyfirst/tailor/contract.py:28
class TailoredPackage(BaseModel):
    ...
```

Rule of thumb. Use a **dataclass** for data you made yourself, and a **Pydantic model** for data
someone else sent you.

### Protocol, a promise about shape

A Protocol says "anything with these methods will do". The code never cares which AI or which
job site it gets, only that it has the right methods.

```python
# applyfirst/tailor/llm.py:16
@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def generate(self, system: str, user: str) -> str:
        ...
```

`GeminiProvider` at [applyfirst/tailor/llm.py:24](../applyfirst/tailor/llm.py#L24) fits this
shape. Swapping to Claude later means writing one new class with a `generate` method and
nothing else changes. Job sites work the same way through `JobSource` at
[applyfirst/sources/base.py:25](../applyfirst/sources/base.py#L25).

### Enum, for a fixed set of choices

```python
# applyfirst/models.py:15
class JobStatus(str, Enum):
```

Use it instead of loose strings like `"new"` and `"sent"`, so a typo becomes an error.

### List comprehensions

One line that builds a list. You see this all over the settings code.

```python
# applyfirst/config.py:48
keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()]
```

Read it as "for each piece split by commas, keep the trimmed piece if it is not empty".

### Keyword-only arguments

A bare `*` in a function means everything after it must be named when you call it.

```python
# applyfirst/saas/worker.py:171
def process_alert(conn, alert, cfg, master_key, *, engine_factory, sender, stats=None) -> str:
```

So a caller must write `sender=...`. That stops two arguments from being swapped by accident.

### SQL with question marks, never with f-strings

```python
# applyfirst/saas/db.py:249
row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
```

The `?` lets SQLite insert the value safely. Never build SQL with f-strings. That is how SQL
injection happens.

### Regular expressions

`re` is used for cleaning text, like the link safety check in
[applyfirst/tailor/plain.py](../applyfirst/tailor/plain.py). Write patterns as raw strings,
`r"..."`, so backslashes stay as typed.

## 4. How the project is built

```
applyfirst/
  models.py     plain data shapes (RawJob, JobDetail)
  config.py     reads settings from the environment
  sources/      one file per job site
  store.py      V1 database
  tailor/       the AI step (prompt, provider, cleanup)
  notify/       V1 email
  pipeline.py   V1 main loop
  cli.py        V1 commands (run, tailor, notify --test)
  saas/         Agad, the multi-user website and worker
tests/          one test file per feature
deploy/         server setup files
```

Each folder does one job. Data flows one way, from the site, to the database, to the AI, to the
email. Nothing reaches backwards.

## 5. Design patterns used here

| Pattern | Where | In plain words |
|---|---|---|
| Protocol (swap the part) | `tailor/llm.py`, `sources/base.py` | Plug in a different AI or job site without touching the rest |
| Pipeline | `pipeline.py:53` `run_cycle` | Search, save, write, send, in that order, every cycle |
| Dependency injection | `saas/app.py:274` `Depends(...)` | FastAPI hands each page the user and database it needs |
| App factory | `saas/app.py:210` `create_app` | Builds a fresh app, so each test gets its own clean copy |
| Tenant guard | `saas/tenant.py` | Every read is locked to one user, so no one sees another's data |
| Envelope encryption | `saas/crypto.py:74` | Each secret gets its own key, and that key is locked by a master key |
| Database migrations | `saas/db.py:113` `migrate` | Numbered steps upgrade old databases safely |
| Polling worker | `saas/worker.py:613` | A loop wakes up, does one cycle, then sleeps with a little random delay |
| Config from environment | `config.py:45` `load_settings` | Secrets live in `.env`, never in the code |
| Dedupe by unique key | `store.py:35` `UNIQUE(source, external_id)` | The database itself refuses to save the same job twice |

## 6. How far it scales

**Today.** One small free server, one SQLite file, one worker process. That is plenty for you and
for Agad's beta, roughly a few hundred users.

What holds it up.

- SQLite WAL mode ([applyfirst/saas/db.py:107](../applyfirst/saas/db.py#L107)) lets the website
  read while the worker writes.
- Jobs are fetched once and shared by every user who wants them, so 100 users watching
  "shopify" costs one search, not 100.
- Pauses between searches keep onlinejobs.ph from blocking us.

**Where it stops.** One worker means one cycle at a time, and SQLite means one server. Past about
a thousand active users, a cycle takes longer than the check interval.

**The next steps, in order, only when needed.**

1. Move from SQLite to Postgres, so more than one server can share the data.
2. Put the jobs on a queue, so several workers can share the work.
3. Run more than one web server behind a load balancer.

Do not build these before you need them. Simple and working beats big and unused.

## 7. How easy it is to maintain

**Strong.**

- About 20,000 lines of Python, split into small files that each do one thing.
- 1,354 tests. Run them before every deploy, and a broken feature shows up in minutes.
- Type hints everywhere, so the editor finds most mistakes.
- Secrets never touch the code or the logs.
- No frontend build step, so nothing breaks when a JavaScript tool updates.

**Weak, and worth fixing.**

- `saas/app.py` (744 lines) and `saas/db.py` (835 lines) are getting long. Split them by feature
  before they pass 1,000 lines.
- Many tests check exact CSS values. That is safe, but every design change also means editing tests.
- The server copy is not a git checkout, so a deploy is done by copying files. A small deploy
  script or a git pull would be safer.

## 8. Best practices to copy into your next project

1. Put type hints on every function.
2. Use a dataclass for your own data and Pydantic for outside data.
3. Hide each outside service (AI, job site, email) behind a Protocol.
4. Keep secrets in `.env`, and add `.env` to `.gitignore` on day one.
5. Use `?` placeholders in SQL, never f-strings.
6. Give every table that belongs to a user a `user_id`, and read it through one guarded helper.
7. Never trust AI output. Check it with Pydantic, then clean it with plain Python, like
   `keep_greeting` and `keep_links` in [applyfirst/tailor/plain.py](../applyfirst/tailor/plain.py).
8. Write a test for every bug you fix, so it can never come back.
9. Keep files under about 500 lines.
10. Start on SQLite and one server. Move up only when real users force you to.

## 9. Commands you will use

```bash
# set up
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # Windows
# source .venv/bin/activate && pip install -r requirements-dev.txt   # Mac or Linux

# run all tests
.venv/Scripts/python.exe -m pytest -q

# run one test file
.venv/Scripts/python.exe -m pytest -q tests/test_tailor_plain.py

# V1, write one sample application
python -m applyfirst.cli tailor

# Agad website on your laptop
uvicorn applyfirst.saas.app:create_app --factory --port 8000
```
