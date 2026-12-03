# Architecture

## Shape of the system

```text
┌──────────────────────┐   ┌──────────────────────────────────────┐
│  apps/web            │   │  apps/desktop                        │
│  Vite + BrowserRouter│   │  Vite + HashRouter                   │
│                      │   │  ┌────────────────────────────────┐  │
│                      │   │  │ src-tauri (Rust)               │  │
│                      │   │  │  • generates a per-launch token│  │
│                      │   │  │  • reserves a loopback port    │  │
│                      │   │  │  • spawns + supervises sidecar │  │
│                      │   │  └────────────────────────────────┘  │
└──────────┬───────────┘   └──────────────────┬───────────────────┘
           │        both render the same       │
           └──────────►  packages/app  ◄───────┘
                             │
                   packages/api-client  (one HTTP boundary)
                             │
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│  services/api  — FastAPI, loopback, token-authenticated          │
│                                                                   │
│   api/ ──► agents/ (LangGraph) ──► rag/ ──► storage/              │
│              │                      │         │                   │
│              └─► models/ ◄──────────┘         ├─ SQLite + FTS5    │
│                  (LLM + embeddings)           ├─ Qdrant (local)   │
│                                               └─ blob store       │
└──────────────────────────────────────────────────────────────────┘
```

Everything above the HTTP boundary is shared between the website and the macOS
application. The one thing that differs is the
[platform adapter](../packages/shared/src/platform.ts): three methods supplying
the API address, the credential, and how to open an external link.

## Why one application package

The requirement was to avoid duplicating logic between web and desktop. Rather
than two apps that import shared components, there is **one** application —
`packages/app` exports a single `<StudyPilotApp platform={…}>` — and the hosts
are thin: an HTML file, a `main.tsx`, a router choice, and a platform adapter.
A screen cannot be added to one host and forgotten in the other, because
neither host contains screens.

Internal packages are consumed **as TypeScript source** through Vite aliases and
`tsconfig` paths. There is no package build step to orchestrate, edits
hot-reload across package boundaries, and `tsc --build` typechecks everything at
once.

## Layout follows the page, not the window

The page area is a CSS container (`@container` on the scroller in
`AppShell`), and every screen's columns are container-query variants
(`@2xl:`, `@3xl:`, `@5xl:`), never viewport ones (`md:`, `lg:`). The
difference is the sidebar: with it showing, the page is 240 pixels narrower
than the window, so a rule written for "a window 1280 wide" was applied to a
page 1040 wide, and a card's buttons spilled out of the card. The Claude
chat's main pane is a container of its own for the same reason, beside its
list of chats.

Three habits keep the rest in: a grid always has a base `grid-cols-1`, so a
column can shrink below its widest child; a row of actions is `flex-wrap`;
and a badge or chip is never wider than what holds it. Viewport rules are
used in one place only, the shell itself: below 768 pixels the sidebar is a
drawer over the page, decided in the stylesheet so it follows any resize.

## Local backend security

A loopback port is not a trust boundary: any process on the machine can connect
to it. The backend is therefore treated as a real service.

- **Every route except `/healthz` requires a shared secret.** `/healthz` is
  open because the Rust shell needs it to detect that the sidecar is up, and it
  reveals nothing but a version string.
- **The desktop generates a token per launch**, passes it to the sidecar in its
  environment, and hands it to the webview through the `backend_info` command.
  It never touches disk.
- **The website never sees a token.** In development the Vite proxy reads the
  backend's token file and attaches the header server-side as it forwards each
  request; in production a reverse proxy does the same. No credential is ever
  present in a browser bundle.
- **The token file is 0600** and the data directory is `rwx------`.
- **CORS** allows only the dev server and the Tauri webview origins, with
  `allow_credentials=False`.
- **The port is ephemeral** on desktop: the shell asks the OS for a free one, so
  two copies never collide and nothing is reachable off the machine.

## Request path for a tutor turn

1. `POST /api/tutor/ask` — authenticated, validated by Pydantic.
2. `run_turn` resolves the session and checks **ownership** of the course and
   document through the repository layer.
3. The model provider is selected, passing through the **two-part consent
   gate**: a cloud provider requires both the stored preference *and* an
   explicit flag on this request. Refusal degrades to offline quoting with a
   warning, rather than failing the turn.
4. The LangGraph supervisor runs:
   `classify → retrieve → (abstain | generate → verify) → recommend`.
5. `retrieve` resolves the permitted chunk ids **first**, then searches only
   within them.
6. `verify` resolves every `[n]` marker against the passages that were actually
   supplied. Markers with no match are **stripped** and recorded as a warning.
7. The turn is persisted with its citations, so reopening the session restores
   it exactly.

### Why the graph is small

There is no autonomous agent loop and no tool calling. The supervisor is a
fixed state machine with at most one corrective retrieval pass. An unbounded
loop over a single student's documents buys nothing and costs tokens, latency
and predictability — and with no tools exposed, text injected into an uploaded
PDF has nothing to invoke.

Deterministic code owns scope and permissions, retrieval, the sufficiency
judgement, citation verification, marking, scheduling, and the recommended next
action. The model owns only explanation text.

## Retrieval

```text
question
   │
   ├─► classify (definition | formula | explanation | general)
   │         └─ sets the dense/sparse weighting
   │
   ├─► resolve permitted chunk ids  ← the access-control boundary
   │
   ├─► dense (Qdrant, cosine)   ─┐
   ├─► sparse (SQLite FTS5 BM25) ┴─► reciprocal rank fusion
   │
   ├─► expand each child hit to its page-level parent
   │
   └─► sufficiency check
            ├─ sufficient → generate a grounded answer
            └─ insufficient → reformulate once, then abstain
```

**Parent/child chunking.** Child chunks are small and are what gets embedded
and matched; parent chunks are page-sized and are what the model receives. A
precise match therefore arrives with enough context to be explainable.

**Why BM25 matters here.** Students ask about named concepts — "what is
stride". Exact term matching is what finds the slide that *defines* the term,
and it carries most of the weight when the built-in embedder is in use.

**Why RRF.** Cosine similarity and BM25 are on incomparable scales. Fusing on
rank alone avoids having to normalise them, which is what keeps the result
sensible when one retriever is much weaker than the other.

**Sufficiency is measured by term coverage**, not by rank score. RRF scores are
scale-free: the top result of a hopeless search scores about the same as the
top result of a perfect one. Coverage — how many of the question's content words
appear in the retrieved passages — is what distinguishes *"my slides discuss
this"* from *"my slides contain the word 'the'"*. A model's own confidence is
never used; it is not a measure of correctness.

## Model providers

All inference sits behind two interfaces in `app/models/base.py`. Each provider
declares whether it `sends_data_off_device`, and whether it is `generative` —
the privacy UI and the consent gate read those flags rather than hard-coding
provider names.

| Provider | Generative | Leaves device | Notes |
| --- | --- | --- | --- |
| `extractive` *(default)* | **No** | No | Ranks and quotes sentences from the student's own material. Cannot hallucinate; cannot teach. |
| `ollama` | Yes | No | Local runtime, optional install. Fine for tutor turns; too slow for a plan with `llama3.1:8b` on an 8 GB Mac (13 minutes for one call). Text only — it refuses image and audio attachments rather than ignoring them. |
| `anthropic` | Yes | **Yes** | Requires consent and `ANTHROPIC_API_KEY`. Reads images. The default for assignment guides when a key is present. No `temperature` is sent — Claude 5.x rejects it. |
| `gemini` | Yes | **Yes** | Requires consent and `GEMINI_API_KEY`. Reads images and audio through the general model (Google's dedicated transcribe model rejects system instructions and answered a bare request with nothing, so it is not used). |
| `openai` | Yes | **Yes** | ChatGPT's models. Requires consent and `OPENAI_API_KEY`. No model id is hard-coded: the account's own list is fetched (cached fifteen minutes), filtered to chat models and ranked newest first, and the first is the default. Reasoning models refuse a temperature, so a refusal is retried without one, and the output budget is doubled to leave room for thinking. Text only. |

**Where a cloud key lives on the desktop.** The desktop engine runs on the
Mac and never talks to the hosted API, so a cloud provider's key has to be
on the Mac. `app/secrets.py` keeps it in the macOS Keychain through
`keyring` (Secret Service on Linux), loads it into the process environment at
startup so the providers keep reading `os.environ`, and never returns it
through the API — `/api/keys` reports only which providers have one and
where keys are stored. The environment wins when it already sets a key. A
`provider_keys.json` from an earlier build is migrated into the Keychain and
deleted; where no keychain backend works, a `0600` file is the fallback and
the UI says so. On a hosted deployment the routes answer 404: keys there
belong to the operator.

Everything kept there is **one Keychain item** holding a small JSON object,
read once per launch and kept in memory. macOS decides who may read an item
by the signature of the program asking, and asks for the login password, item
by item, when it does not recognise it; with one item per key a rebuilt app
asked five times before it could start. The separate items of an earlier
build are moved into the one and deleted, an item the user would not unlock
is left and tried again at the next launch, and an item that could not be
read is never written over. A save reads the item again first, so two
StudyPilot processes do not lose each other's keys.

**Starting the engine.** The shell spawns the sidecar, holds the process from
that moment, and waits for `/healthz` for as long as the process is alive: a
start can be slow because the bundle is unpacking or because macOS is asking
the user a question, and neither is a failure. It fails at once when the
process exits, with the engine's last output as the reason, and only after
five silent minutes otherwise. A start that could go differently a second
time is tried again before anything is shown. The window says where to look
when a start runs long, and both it and the failure screen can start the
engine again through `restart_backend`, so quitting the app is never the way
to recover.

`GenerationRequest` carries optional `attachments` (image or audio bytes). A
provider that cannot read them raises rather than answering without them —
answering about a file it did not see would be answering a different
question. `ProviderInfo.accepts_images` / `accepts_audio` are what the
ingestion path checks before handing a brief to a model.

Embeddings follow the same pattern: `hash` (no download, offline, weak),
`model2vec` (~30 MB, CPU-only, recommended), `sentence-transformers` (best
local quality, ~1 GB). Every indexed chunk records the model that produced its
vector, and a dimension change invalidates the collection rather than silently
mixing incompatible vectors.

Configure with environment variables on the backend, never in the frontend:

```bash
STUDYPILOT_LLM_PROVIDER=ollama
STUDYPILOT_EMBEDDING_PROVIDER=model2vec
```

## Storage

SQLAlchemy 2.0 models with no SQLite-only column types, so the same schema
backs a hosted PostgreSQL deployment. SQLite-specific physical structures —
the FTS5 index — live behind `app.rag.sparse.SparseIndex`.

**The repository layer is the authorisation boundary.** Every method that
touches private content takes an explicit `user_id` and filters on it. Route
handlers never build queries. `NotFoundError` is returned identically whether a
row is absent or owned by someone else, so the API cannot be used to probe for
another user's documents.

A subtlety worth recording: `SparseIndex` takes the caller's `Session` and runs
through it. SQLite allows one writer at a time, so opening a second connection
deadlocked against the request's own open transaction — and because index
failures are non-fatal by design, it did so *silently*, leaving documents
indexed for dense search only.

Uploaded files are content-addressed by SHA-256, which gives free
de-duplication and makes it impossible for a row to point at a file whose
contents have changed.

## Desktop execution model

```text
StudyPilot.app launches
   │
   ├─ window paints immediately (shows "Starting the engine…")
   │
   └─ background thread:
        ├─ reserve an ephemeral 127.0.0.1 port
        ├─ generate a 32-byte token
        ├─ spawn the bundled sidecar with STUDYPILOT_{PORT,API_TOKEN,DATA_DIR}
        ├─ poll /healthz until ready (45 s budget)
        └─ publish the address + token

   webview's first `backend_info` call awaits readiness
   on quit → the sidecar is killed (idempotent, covers both exit paths)
```

The backend is bundled as a **single self-contained ARM64 executable** built by
PyInstaller, so the installed app depends on no Python interpreter, no virtual
environment, no Docker, and nothing on the user's `PATH`. Data lives in
`~/Library/Application Support/StudyPilot/`, resolved by Tauri rather than
hard-coded.

Startup is asynchronous because a one-file PyInstaller bundle self-extracts on
cold launch (about six seconds). Blocking the setup hook would show an
unresponsive window for that time.

## Ingestion

For PDFs, deterministic end to end — no model is involved, so the output is
identical on every run and works with nothing installed:

```text
validate (magic bytes, size) → extract (PyMuPDF) → detect topics
  → parent/child chunks → embed → index (dense + sparse) → persist provenance
```

Partial failure is a first-class outcome. A deck where half the slides are
images still gets indexed, and the document is marked `partial` with the reason
attached rather than reported as a success.

**PowerPoint.** A `.pptx` is recognised by its contents (an OOXML package with
a presentation part), read with python-pptx, and drawn slide by slide into a
PDF with PyMuPDF at the shapes' real positions — text boxes (titles larger,
so heading detection finds them), tables cell by cell, pictures, charts as
their text, speaker notes in a grey strip below the slide. The rendered PDF
is stored as an asset, its key recorded in `extraction_meta["rendered_pdf"]`,
and `/documents/{id}/file` serves it in place of the original; everything
after that — extraction, bounding boxes, previews, topics, highlights, the
pdf.js reader — is the PDF path unchanged. Text is drawn with FiraGO from
`pymupdf-fonts`, because the Base-14 fonts render bullets, dashes and Greek
letters as "?".

**Old PowerPoint (.ppt).** The 1997-2003 binary format is read directly:
`olefile` opens the compound file, and `ingestion/ppt.py` walks its records —
the current edit's persist directory (so incremental saves resolve to the
live slides), the slide list with its placeholder text, each slide's
OfficeArt drawing for anchors, inline text boxes, pictures and groups, and
the notes list. The result is rendered exactly as a `.pptx` is: words,
bullets, JPEG/PNG/BMP pictures, speaker notes, and Windows metafiles.

`ingestion/metafile.py` draws the metafiles. A WMF or EMF is not a picture
but a list of recorded drawing commands for the Windows graphics layer, and
old decks keep diagrams, MathType equations and pasted screenshots that way.
The module plays the records back onto the PDF page as vector drawing —
pens, brushes and fonts through the object table, polylines, polygons,
rectangles, ellipses and text, mapped from the file's window onto the
shape's rectangle — and places a bitmap wrapped in a metafile (a single
`DibStretchBlt` or `StretchDIBits` record, the usual shape of a pasted
screenshot) as the image it is. Office stores a metafile deflated behind a
header carrying its frame; `unwrap_office_blip` reads both. It is a subset
on purpose: clipping, raster operations, arcs and hatched brushes are
skipped, and text is set in the nearest standard PDF font, so an equation
is readable rather than typeset. A record that is not understood is ignored
and the rest still appears; a metafile with nothing drawable is counted and
reported. Macintosh PICT pictures are still not drawn.

**Archives.** A `.zip` is read with the standard library and a `.rar` with
`bsdtar` (libarchive), into memory and a private temporary directory, with
path checks, a member cap and size caps. Each readable member goes through
the single-file ingestion as its own document; the archive is not kept.

Every indexed item retains: owner, course, document, version, page number,
section, element type, bounding box, source text, and the embedding model
version. The bounding boxes are what make a citation clickable — the reader
draws them over the rendered PDF.

**Scanned PDFs.** When extraction finds no text on any page and the upload carried a reader whose provider can read images (the consent decision travels with it), each page is rendered at 150 dpi and transcribed by the vision model, up to `max_ocr_pages`; the text replaces the empty extraction in place, so topics, chunks and citations follow the normal path. Without such a reader the document stays partial with a hint.

**Local transcription.** faster-whisper on the CPU, int8. MP3 and M4A are decoded with PyAV here rather than by faster-whisper's own call, which passes an argument newer PyAV releases dropped; the voice-activity filter is off because it needs onnxruntime, which the packaged app does not carry.

### Notebooks and HTML pages

`ingestion/notebook.py` gives a Jupyter notebook and an HTML page the same
treatment as a deck: laid out as a PDF, which is kept as the document's
rendered asset and is what is read, indexed, cited and shown.

A notebook's cells are turned into HTML — Markdown cells by a small converter
(headings, lists, tables, fences, emphasis; a link keeps its words and loses
its address), code cells as their source followed by the outputs saved in the
file: printed text, error traces with their colour codes removed, figures.
Long output is clipped to its head and tail. An HTML file is taken as it is.
Either way the HTML then passes through one cleaner that keeps structure,
text and pictures embedded as `data:` URIs, and drops everything else with
its content: scripts, styles, forms, frames, navigation, hidden elements and
the prompts a Jupyter export decorates cells with. A picture with any other
source would have to be fetched, and is left out and counted instead, so
opening a file never makes a request. PyMuPDF's Story engine flows the clean
HTML onto A4 pages; an `h1` or `h2` starts a page once the previous section
has said something, so a page is a section that can be explained as one.

Nothing is executed. Mathematics stays as the LaTeX the author wrote.

Text is read from every PDF with ligatures split back into letters
(`TEXT_PRESERVE_LIGATURES` off), which matters here because the layout engine
sets "fi" and "fl" as single glyphs, and matters for typeset lecture PDFs for
the same reason: "ﬁlter" has to be found by a search for "filter".

### Image and audio briefs

A photographed brief or a recording cannot be read without a model, so
`app/ingestion/media.py` is the one place a model enters ingestion. It
produces the same `ExtractedDocument` the PDF path does — one page holding
the transcript — and everything downstream is unchanged. The rules that
follow from a model being involved:

- the file type comes from the bytes, never the name or the declared type;
- the document records what read it (`extraction_meta.extractor`:
  `vision:anthropic`, `whisper-small`, `transcribe:gemini`) and the upload
  response warns the student to check the transcript against the original;
- images need a provider with `accepts_images`; audio tries a local
  `faster-whisper` model first (optional `[audio]` extra — nothing leaves the
  machine; PCM WAV is decoded in-process so the common case does not depend
  on PyAV, whose API has changed across versions) and falls back to a
  provider with `accepts_audio` under the same consent gate as the tutor,
  controlled by `STUDYPILOT_AUDIO_TRANSCRIBER`;
- a provider that cannot read the file refuses with a message naming what is
  needed, and the document is marked `failed` rather than indexed empty.

## Folders on this Mac

The desktop app sits next to the student's files, so a course folder is
linked rather than uploaded. `ingestion/local_folders.py` lists the
indexable files under it (hidden entries, symlinks and a few well-known
junk folders skipped, 500 files a scan), and indexes each **in place**: the
pipeline is handed the file's own path, nothing is written to the blob
store, no page previews are rendered, and the document row carries
`source="local_folder"`, the absolute path and `mtime:size` as its version.
A `.pptx`/`.ppt` keeps the PDF rendered from it, and a GIF/BMP/TIFF is
indexed from its converted bytes, because those are what the reader and
the vision model need.

A scan runs in a thread with its own session, one at a time, in two phases.
First a `pending` row is written for every file that will be read, so the
Library lists the whole folder within a second as "Queued"; then the files
are read, documents (PDF, decks: seconds each) before images and recordings
(a model call each), and each row turns "Indexed" as it is reached. The
Library polls progress (phase, done/total, current file) every 1.5 s. A
rescan compares each file's version with the stored one: unchanged files
are left alone, changed ones are removed and re-read, deleted ones removed.
`/documents/{id}/file` reads a linked file from disk only while its path
still lies inside a folder the user has linked; unlinking drops the
documents, since the app may no longer read those files. Hosted deployments
answer 404: there is no folder of the user's on a server.

## Google Drive

A linked Drive folder is the one case where a document's bytes are not here.

```text
Settings → Connect  ──►  Google consent (PKCE, drive.readonly)  ──►  callback on
the backend's own port (desktop) or the hosted API's registered URL
```

* **The app's own client.** `scripts/build-sidecar.sh` takes
  `GOOGLE_OAUTH_CLIENT_ID/SECRET` from `.env.local` and the PyInstaller spec
  ships them as `google_client.json` inside the sidecar, so a user never
  types one: Settings shows a single Connect button, as Colab does. Without
  a bundled client the Settings fields remain. A *Desktop app* client's
  secret is not confidential by Google's definition, which is why shipping
  it is the documented arrangement.
* **Scope.** `drive` (read and write): the app reads the folders the
  student links and writes notes back into a `StudyPilot Notes` subfolder of
  one, and nothing else. A connection made under the earlier read-only scope
  is reported as such and must be made again before saving.
* **Sign-in.** `app/integrations/google_drive.py` speaks OAuth 2.0 with PKCE
  and the four Drive calls the app needs (`about`, `files.list`, `files.get`,
  `files.export`). No Google SDK: they are plain HTTPS through `httpx`. The
  state the browser brings back must match a flow this process started
  (`oauth_flows`, 15-minute lifetime, used once); the verifier never leaves
  the process. The desktop opens the consent page in the default browser and
  Google redirects to `http://127.0.0.1:<port>/api/integrations/google/callback`,
  which a *Desktop app* client accepts on any loopback port. A hosted site
  uses a *Web application* client with its callback URL registered.
* **Tokens.** Stored in `drive_connections` as a Fernet ciphertext. The key
  is 32 random bytes kept in the macOS Keychain on the desktop (`app.secrets`)
  and derived from the operator's secret when hosted. The API reports
  "connected as …" and never a token.
* **Import.** `drive_import.import_files` walks the folder (bounded at 300
  files a run), fetches each importable file — PDF, `.pptx`, and Google Docs
  or Slides exported as PDF — and runs the ordinary ingestion with
  `source_bytes` and `keep_previews=False`. The pipeline writes the bytes to a
  temporary file for the extractor and drops them; the document row carries
  `source="google_drive"`, the Drive file id and its `modifiedTime`. No blob,
  no page previews: a deck costs its text, topics, chunks and vectors. (A
  `.pptx` keeps the PDF rendered from it, because that rendering is what the
  reader shows and Drive has nothing to stream instead.)
* **Reading.** `/documents/{id}/file` sees `source="google_drive"`, fetches
  the file from Drive with the stored token (refreshed when expired) and
  passes it straight through. The reader therefore needs the connection to
  be live; without it the route answers 409 and says so, while the index —
  search, citations, page text — keeps working.
* **Writing.** `write_file` creates or overwrites a file by name inside a
  folder (multipart upload), `ensure_folder` makes the notes subfolder once.
  The only writer today is "Save to folder" on a note.
* **Sync.** A linked folder (`drive_links`) is re-walked on "Sync now": a file
  whose `modifiedTime` moved is removed and read again, a new file is indexed,
  and a document whose file is no longer in the folder is removed with its
  index. Nothing is ever written to Drive.

## Assignment guides

`app/assignments/graph.py` is a LangGraph state machine that turns an
assignment brief into a step-by-step plan grounded in the course's lecture
material; `app/assignments/planner.py` holds the node implementations:

```text
prepare ─▶ requirements ─▶ retrieve ─▶ draft ─▶ ground ─┬─▶ finish
                              ▲                          │
                              └── one corrective pass ───┘
```

The same discipline as the tutor graph: no tool calling, every decision
that matters made by code, and a bounded loop. The corrective pass runs
once, and only when two or more steps were held back purely because their
wording did not match the passages retrieved for the *requirements*: the
graph retrieves again with those steps' own words, re-drafts against the
larger pool and re-grounds. A step still uncovered after that is beyond the
slides, and the plan says so.

**Memory.** The route loads the student's decisions on the previous draft of
the same brief, and the terms they have already accepted as beyond the slides
anywhere in the course, into the graph state. The `draft` node shows them to
the model (do not re-propose what was declined; keep what was approved,
still marked beyond); the `ground` node applies them by code — a pending
`beyond` step with the same title as one the student declined stays
declined, an approved one stays approved, and a grounded step is never
touched. Decisions are carried, never invented. Persisted plans in
`assignment_plans` are the memory store; on the desktop that is the SQLite
file in the app's data directory.

Two model calls per pass (three with the corrective pass), all returning JSON that is parsed and validated rather
than trusted: one reduces the brief to its requirements (deliverables,
constraints, criteria, tools), one drafts steps against those requirements
and the retrieved passages. Output budgets are generous (4,000 and 8,000
tokens) because the first real run was cut off mid-array; a response that
is still cut off is salvaged object by object, and the plan says so. The
request's database transaction is released before each model call: a plan
takes a model a minute, and an 8B model on a laptop a quarter of an hour,
and holding a transaction that long blocks every writer on SQLite and pins a
pooled connection on PostgreSQL. On-device models get a 15-minute timeout,
cloud ones a few minutes. Retrieval is scoped to documents of kind
`lecture` and `textbook` only — citing another brief as evidence that the
slides cover something would be circular.

**The grounding rule is code, not the model.** A step is `slides` only when
it cites at least one real passage marker, the model did not itself flag it
as beyond the material, *and* the step's content terms are mostly present in
the passages it cited (the same term-coverage test the tutor uses). Anything
else is `beyond`: its approval state is `pending`, and it carries a
disclosure — written by code, so it reads the same every time — naming the
terms the lecture material does not cover. The model's own flag can hold a
step back but never promote one. The expensive mistake is telling a student
their slides cover something they do not.

The plan never contains the work. The system prompt forbids writing code,
analysis or report text; a step says what to do, why, and where the lecture
material shows how. The course's integrity policy is passed through.

Without a generative provider the planner still answers, honestly: the
brief's numbered lines become requirements, each gets the passages that
match it, and the plan says in its warnings that no model was used.

Plans persist as JSON in `assignment_plans`; approving or declining a step is
a repository operation that refuses to change a grounded step, so the record
of which steps ever needed a decision stays intact.

### Checking an attempt

`app/assignments/review.py` reviews the student's own attempt at one step:
verdict (`on_track` / `needs_work` / `off_track`), the specific errors with
why each is wrong according to the lecture passages, and exactly one hint.
The hint's level — concept, rule, approach outline, analogous example, line
by line — is decided by code from how many reviews the step already has, so
the model cannot skip to the end on the first ask, and the system prompt
forbids writing the solution or rewriting the attempt. Evidence is retrieved
from lecture material for the step's subject and for what the attempt talks
about; markers are verified like the planner's. Reviews persist in
`assignment_attempts`, oldest first, so the ladder survives a restart and the
student can see how their reasoning changed. Without a generative provider
the route answers 409 with what to do, not a hollow review.

## Assignments worked out by several models

`app/council` runs a discussion between models; `engine.py` is the procedure,
`prompts.py` what each model is told at each stage, `service.py` the job.

Four seats, in a fixed order: Claude, ChatGPT, Gemini, the local model. A seat
is filled when its provider is available and, for a hosted one, the two-part
consent gate is open. A discussion needs two.

```
draft ─▶ review ─▶ answer ─▶ judge ─▶ agreed version ─▶ vote ─┬─▶ done
 (all)    (all)   (authors)  (neutral)     (lead)       (others) │
                                                  ▲              │ objections:
                                                  └── revise ◀───┘ answer ─▶ judge
```

1. **Draft.** Every model answers alone, so one model's mistake is not copied.
2. **Review.** Every model reads the others' drafts and raises issues — a
   mistake or a better approach — each with a reason and a reference, and
   names the draft that is best to build on. An issue about its own draft, an
   unknown author or with no reason is discarded.
3. **Answer and judge.** Each author accepts an issue or defends the draft. A
   defended issue goes to a model that is neither its author nor its
   reviewer, which upholds or dismisses it. With two models there is no third:
   the issue stays contested and whoever writes the agreed version decides it
   on its merits.
4. **The agreed version.** The author of the best-voted draft (a tie goes to
   the earlier seat) writes one version with every settled correction applied.
5. **Vote.** Every other model agrees or objects. An objection is not a veto:
   the lead answers it and a neutral model rules, as in stage 3. Objections
   that stand are worked in and voted on again, three rounds at most.

The outcome records how it ended: `unanimous` (everyone voted for it),
`settled` (nothing left open, possibly because an objection was ruled
against, which is listed with its ruling), or neither, in which case the
remaining objections are kept beside the answer. A vote that cannot be read
is not agreement, and a model that failed to vote is not counted as agreeing.

Replies that code has to read — reviews, defences, rulings, votes — are
delimited text (`=== ISSUE ===` blocks of `field: value` lines), not JSON,
because the answers are full of LaTeX.

A hosted model that fails is asked twice more before it is left out of a
stage; "overloaded, try again" is the commonest failure and lasts seconds. A
local model writes a few words a second, so it is asked for at most 900
tokens and given five minutes, is not retried, and can be unticked for a run.
Answers are taken as they arrive, so a fast model's draft is on screen while a
slow one is still writing, and a stop is noticed while waiting.

The job (`service.py`) runs in a thread with its own session and writes each
draft, issue, ruling and vote to its `council_runs` row as it happens; the
assignment page polls the row. The references are the documents the student
ticked, limited to the brief's course: one retrieval per requirement of the
brief, merged and numbered, so that each part of the assignment brings its own
passages. Completing the assignment requires a guide the models have already
agreed, and is written by following it.

## Folders

`course_folders` groups a course's files, among its lectures or among its
assignments (`section`). `documents.folder_id` is a plain column, not a
foreign key: deleting a folder clears it and leaves the documents in the
course. A document can only be filed in a folder of its own course.

## The Claude chat

Website only. `app/assistant/` is a chat that runs on a Claude API key the
account brings, with the shape of a chat application: conversations
(`assistant_threads`), projects (`assistant_projects`) whose instructions and
files every conversation in them is given, and attachments
(`assistant_attachments`, bytes in the blob store's keyed area).

**The key.** `assistant_keys` holds one Fernet ciphertext per account, opened
by a key derived from the operator's secret (hosted) or generated into the
Keychain (single-user). It is checked against Anthropic before it is saved and
is never returned; the API reports that one exists and its last four
characters. On a hosted site the operator's own `ANTHROPIC_API_KEY` is not a
fallback: anyone who can sign up would be spending it.

**A turn** (`service.run_turn`) is a manual tool loop over the Anthropic SDK's
streaming Messages API: the reply's text is passed to the browser as JSON
lines while it is written; a tool call is run here by `tools.Toolbox` and its
result sent back; repeat until there is nothing more to do. It runs on its
own database session, because the request's is closed once the response is
streaming.

**The stored conversation is append-only**, and stored exactly as the API
returned it. Claude Fable 5.2 and Opus 5.5 sign each thinking block against
everything before it — system prompt, tools, earlier messages — and refuse a
request that replays one after an edit. So a turn only appends; an attachment
is a small placeholder in the stored message and is expanded to the same
bytes on every request; the system prompt and tool list are fixed text. Two
things can still change a conversation's opening: an edit to its project's
instructions or files, and a new release changing the prompt. Either is
answered once, by dropping the thinking blocks and sending again.

**What is never run.** A reply cut off at the length limit or declined
part-way can hold a tool call with half its input, so those calls are
answered with an error. Tool inputs are checked against their schemas here,
since streamed inputs are not validated by the API. A declined request is
removed from the conversation rather than left to be declined again; declines
are first retried by Anthropic on its recommended fallback model.

**The tools** act as the signed-in account through the same repositories the
screens use: list and create courses, list files, make, rename and remove
folders, move and rename files, add an attachment to a course (the ordinary
upload path), search and read course text, save a note. None deletes a file
or a course. Each commits or rolls back on its own.

### Connectors and plugins

**A connector** is a remote MCP server (`assistant_connectors`). The chat
never speaks MCP itself: each request names the account's switched-on
connectors in `mcp_servers`, with a matching `mcp_toolset`, and Anthropic's
API reaches them. This application stores an address and, encrypted like the
Claude key, an optional access token. A call arrives in the reply as
`mcp_tool_use` and `mcp_tool_result` blocks, which are stored and echoed like
everything else; the tool list each server gave is recorded in the
conversation (`mcp_tool_listing`), so it stays the same from request to
request.

The API refuses a history that names a connector it was not given. So when a
connector is switched off or removed, a conversation that used it is rewritten
once at the start of its next turn (`retire_connectors`): the calls become a
record the screen still shows and that is sent to Claude as a plain account of
what was returned, and the thinking blocks go, because the history has been
edited.

**Signing in to a connector** (`connector_auth.py`) follows the MCP
authorisation specification. The connector's protected-resource metadata
names its authorisation server; this application registers with it on the
spot (or, where there is no registration endpoint and the site has a public
address, identifies itself by the document it serves at
`/api/assistant/connectors/oauth/client.json`); the browser goes to the
authorisation page with a PKCE challenge and returns to
`/api/assistant/connectors/oauth/callback` carrying a state that works once.
The code is exchanged for an access token, which becomes the connector's
token, and a refresh token, used to renew it shortly before it expires. All
of it is stored encrypted on the connector's row.

These are the only requests this backend makes to addresses a user supplied,
so each is guarded: `https` only, the host must resolve to public addresses,
the request is sent to the address that was checked (with the certificate
still verified against the name), redirects are followed for GET only and
re-checked, and replies are limited in time and size. After a hosted
sign-in the browser is returned only to an origin the deployment itself
names, never to one the request claims.

**A plugin** (`assistant_plugins`) is an archive in the layout Claude's own
plugins use. Only text is read from it, in memory, under limits; nothing is
unpacked or run. Its skills are listed in the system prompt by name and
description and read on demand through two tools (`load_skill`,
`read_skill_file`), which is how a large skill costs nothing until it is
used. A command is a prompt: typing `/name` stores its instructions beside
the message for Claude, while the screen shows only what was typed. Remote
MCP servers a plugin declares become connectors, switched off until the
student turns them on. Agents, hooks and servers that start a local program
are reported as left out.

## Concept map

`app/learning/concept_map.py` builds the course's topic graph with no model:
nodes are stored topics; edges are stored prerequisites (solid) and the order
topics appear in each document (dotted) — lecturers teach in an order for a
reason, and without those edges a course with no stated prerequisites is a
map of islands. Each node carries the student's mastery label, and
`revisit_first` lists weak topics with no weak predecessor: the place to
start. The route returns the structure and a Mermaid rendering; topic names
are stripped of Mermaid syntax and quoted before they reach a label.

The frontend's `MermaidDiagram` loads Mermaid on first use with
`securityLevel: 'strict'` — no click handlers, no HTML labels — and the same
component renders a ```` ```mermaid ```` fence in a tutor answer. A diagram is
a picture; one that does not parse is shown as its text with a plain message.

## Slide study view

Opening a course (`/courses/:id`) lists its lectures as folding sections of
slide thumbnails. The thumbnails are drawn in the browser from the document's
own file — one fetch per open lecture, each slide rendered when it scrolls
into view — because a document read in place (a linked folder, Drive) has no
stored previews to serve.

A slide opens at `/study/:documentId?page=n`: two thirds of the screen is the
explanation, one third the original page (`PdfPageView`, the reader's own
component), and an Ask prompt runs along the bottom.

`app/learning/slide_guide.py` writes the explanation. The model receives the
slide's extracted text, the headings either side of it, the course and
lecture titles and — when the provider reads images — the page itself rendered
to PNG, so figures and typeset equations are read rather than guessed from
the text layer. It replies in a delimited format (`=== SLIDE | kind | title
===` blocks, then `=== VIDEOS ===`), not JSON: a backslash in `\frac` inside
a JSON string is exactly what models get wrong. The parser is tolerant — a
reply with no header is one slide, an unknown kind is an explanation — and
strips any link the model wrote.

Three rules are enforced in code rather than asked for:

- **Kinds separate the slide from what was added.** `background` and
  `example` slides are the model's own; the API marks them `beyond_slide` and
  the reader labels them.
- **No model-written links.** The model supplies search phrases; the backend
  builds YouTube *search* URLs from them. An invented video address is a dead
  link; a search always leads somewhere.
- **Pictures are data.** A ```` ```mermaid ```` fence is drawn by Mermaid in
  strict mode; a ```` ```plot ```` fence is a JSON object of number pairs,
  validated field by field in `lib/plot.ts` and drawn as an SVG line chart
  (`PlotChart`). Nothing in either is evaluated, and one that does not parse
  is shown as its text.

Guides are stored in `slide_guides`, one per page, and returned from then on;
`POST …/guide` with `regenerate` replaces one. `GET …/guide` never calls a
model. Without a generative provider the response is the slide's own text,
said to be that and **not stored**, so choosing a model later gets the slide
explained the next time it is opened. The consent gate is the tutor's: the
stored setting and the flag on the request, both.

The Ask prompt is the existing tutor graph in question mode with the page
attached; each message records the page it was asked on (`meta.page`), which
is how a slide shows its own questions rather than the whole deck's
conversation. The client waits for a 600 ms dwell before requesting a guide,
so flicking through a deck does not send every slide to a model.

### Terms and symbols first

When a slide uses any technical term, abbreviation or symbol, the model is
told to open with a teaching slide of kind `terms` that holds only tables:
`Term | What it means`, and `Symbol | Name | What it means`, the name being
the symbol as it is said aloud and the meaning carrying its unit. The parser
moves that slide to the front if the model put it elsewhere, so the order is
a property of the code and not of the reply. Definitions of what is on the
slide are not marked *Beyond the slide*.

### The checkpoint: is the explanation whole?

A reply can stop anywhere. With reasoning models the output limit covers the
thinking as well, and a slide with twenty terms needs a long table before
the explanation starts: at 5,200 tokens that table was all there was room
for, the provider's `max_tokens` stop was not looked at, and half a table
was kept as the explanation. Three things now stand in the way.

- **Providers say when they stopped.** `GenerationResult.truncated` is set
  from Anthropic's `stop_reason`, OpenAI's `finish_reason`, Gemini's
  `finishReason` and Ollama's `done_reason`.
- **`learning/guide_check.py` reads the explanation against the slide.** It
  is code, not a model, so the same input gives the same verdict and it can
  be run on an explanation kept earlier. It reports a reply that was cut off
  (the provider said so, a fence was left open, a table row stops mid-way),
  one that defined the terms and explained nothing, and one that skipped
  points: the slide's text is joined back from wrapped lines into sentences,
  links and the multi-line reference at its foot are dropped, and a sentence
  whose distinctive words barely appear in the teaching slides is a missed
  point. It errs towards passing: a false alarm costs a model call.
- **`write_guide` asks again.** Up to `MAX_ATTEMPTS` (3) for a reply that
  stopped or taught nothing, once more for one that left something out, each
  time with the problems as instructions and more room. The best attempt is
  kept, with the verdict in `check` on the response. `GET` re-runs the check
  on what is stored, and the slide screen rewrites a stored explanation that
  fails it, once per slide per device, so a slide a model cannot finish does
  not cost a call on every visit.

### The illustrator

Figures are a call of their own (`learning/guide_visuals.py`), made beside
the writer's on a second thread and shown the slide image, so neither is
squeezed by the other's length. The writer is told not to draw. The reply
is blocks of data, each validated on the server by the rules the app draws
with, re-serialised, and placed as `visual` slides after the explanation:

- ```` ```diagram ```` — nodes (label, a one or two sentence `detail`, an
  optional group and shape), labelled edges, and an optional `walk` of
  stages. The app builds the Mermaid source itself (`lib/diagram.ts`): ids
  are counters and every label is quoted and escaped by code, so no label
  can break the figure. `InteractiveDiagram` lets a part be chosen in the
  drawing or by name to read its detail, lights it and its links, and steps
  through the walk; a left-to-right figure much wider than its card is
  redrawn top to bottom. Colours come from the theme tokens. If Mermaid
  fails, the parts and links are still listed and every detail still opens.
- ```` ```explore ```` and ```` ```plot ```` as before. An expression is
  compiled on the server by a Python port of the app's grammar
  (`learning/expression.py`) and sampled over its range, so a curve the app
  would refuse or that has no values is caught before it is kept.
- ```` ```mermaid ```` only for sequence, state, mind-map and timeline
  diagrams.

A block that fails validation is sent back once with the reason. A slide
that states a formula and came back with nothing to vary is sent back too.
What still fails is left out, and the explanation is kept without it.

### An assignment's files and the student's style

A brief is a document of kind `assignment`. What came with it is a document
of kind `assignment_file`, filed in the same course folder (section
`assignments`); that folder is the whole association, and a brief with none
is given one, named after it, when its first file is added. Uploads and
archive members take a `folder_id`; a linked local folder (`LocalFolderLink`)
carries a `kind` and a `folder_id`, so its files land beside the brief.
`assignment_file` documents are not briefs and not lectures: they are left
out of the assignments list, the course's slides, quizzes and exam analysis.

Because the folder is the only place such a file is shown, deleting an
assignment's folder deletes what is in it: the files, their pages, passages
and index entries, and any link to a folder on disk; the briefs too, unless
asked to be kept. It is asked about first, with the counts. A folder of
lectures still only groups them, since a lecture is listed with or without
one. `DELETE /api/courses/{id}/assignment-files/unfiled` removes files that
an earlier version left in a course after their folder was deleted, and the
Assignments screen says when there are any.

More kinds of file are read, because an assignment is rarely a PDF.
`ingestion/textfiles.py` lays text, Markdown, code and data files, and Word
documents, out as pages through the notebook renderer: text and code as
written under the file's name, the first 200 rows of a `.csv`, a `.docx`
with its headings, lists and tables read from its XML with the standard
library. A file is taken for text by its name and by decoding as text; a
Word file by containing `word/document.xml`. Nothing is executed. Archives
and folder scans pass over `node_modules`, `venv`, `__pycache__`, build
output and dot-folders.

In a council run (`council/service.py`) the brief's files are read whole
(`files_text`) and given to every model under their names. The room for them
(35% of a model's budget) is shared from the shortest file up, so a long
notebook cannot push a short marking scheme out; a file that is cut says so,
and its ids are always added to the run's references so the rest can still
be retrieved and cited. The coaching plan's retrieval scope includes them
too.

Writing samples are a table of their own (`writing_samples`: the text only,
per user, at most five). They are not documents, so they are never indexed,
retrieved or cited. For a `solution` run, `style_excerpt` takes passages
from the opening, middle and close of each sample, stopping at the
reference list, and the task gains `STYLE_RULE`: write in this manner, take
nothing of what it says, and where a habit would break the brief the brief
wins. A `guide` run is not given the sample.

### Working in a folder without indexing it

Adding a folder to an assignment read and indexed every file in it before
anything could be asked: 478 files, most of them recordings in a data set,
minutes of work for something never opened. A linked folder is now a row
with a path (`workspaces`) and nothing else. `POST /api/workspaces` returns
at once; the count shown beside it is names and sizes from a directory walk
with a time limit. Desktop only: a hosted deployment has no file system of
the user's.

A conversation started in one is an `AssistantThread` with `workspace_id`.
`run_turn` then adds five tools (`assistant/folder.py`) to the chat's own and
a section to its system prompt:

- `folder_list`: a directory, or the inside of a zip, a few levels deep.
  More than twelve files of one kind in a directory are one line.
- `folder_read`: a file as text, by type (PDF by page, Word, PowerPoint, a
  notebook's cells and saved outputs, HTML without its markup, text and
  code), 40,000 characters a part. `archive.zip!/path` reads a member in
  place. A recording gives its length; a picture cannot be seen.
- `folder_search`: lines containing some words, across readable files.
- `folder_unzip`: into a folder beside the archive, with the usual refusals
  (a member path with `..`, an absolute path, a link, a size past the cap).
- `folder_write`: a new file; a bare name goes to `StudyPilot output/`, and
  a path ending `.docx` is written as a Word document from Markdown.

Three rules are enforced in code, not asked of the model. Every path is
resolved and must still be under the root, so `..`, an absolute path and a
symlink leading out are all refused. An existing file is replaced only
inside the output folder; nothing is deleted. And nothing is executed: there
is no tool that runs code, and the prompt says to write runnable code and
leave results to be filled in rather than state a number it did not read.

The discussion between models has no tools, so when a brief's folder has a
linked folder it is given `Folder.digest()`: the listing and the text of the
readable documents, smallest first, read from disk as the run starts. A run
also carries `instructions`, what the student asked for in their own words,
put to the models as that.

A selection of more than sixty files is no longer uploaded without asking:
it is held, with the time it will take and the faster way said.

### Several models in a folder, and running what they wrote

The chat in a linked folder is one model with tools. The discussion between
models has no tools, and four models each exploring a folder with tools would
be four times the cost for four different pictures of it. So a folder run
(`council/team.py`, state in `team_runs`, routes in `api/routes_team.py`)
gives every model the same picture and goes in stages a student can see.

1. **Explore.** One hosted model is the scout. It has no tool calls, so it
   works by a text protocol (`council/folder_agent.py`): it replies with
   `=== LIST ===`, `=== READ ===`, `=== SEARCH ===` or `=== UNZIP ===`
   blocks, the app runs them through the same `Folder` as the chat's tools
   and shows it the results, up to ten rounds, until it replies with a
   `=== DOSSIER ===`: what is asked, what the folder holds, the patterns of
   the code, the key files, the open questions.
2. **Requests.** Every other model reads the dossier and the key files in
   full and answers with `=== NEED ===` (another file, which is added for
   everyone) or `=== QUESTION ===`. Questions are merged by word overlap, so
   one asked twice is put once and says who asked.
3. **Answers.** If there is a question the run stops as `waiting_answers`.
   Nothing is planned or written until the student has answered or said to
   go on; an unanswered question is given to the models as unanswered, and
   they must state what they assumed.
4. **Plan, then work.** Each is one `Discussion` from `council/engine.py`,
   unchanged: drafts alone, reviews, defences, a neutral ruling, synthesis, a
   vote. The task in a folder asks for files as `=== FILE: name ===` blocks.
   `split_files` reads them and `write_files` saves them under
   `StudyPilot output/` whatever they were called; a name that climbs out of
   it is refused, since that would be one of the student's own files.
5. **Run.** The lead proposes one command. `council/runner.py` accepts only
   `python <script in the folder> [arguments]`, parsed into words and never
   given to a shell, so `;`, `|`, `&&`, a redirect and `-c` are refused. The
   run then stops as `waiting_approval` with the exact command, and nothing
   is executed until `POST .../team/run` says `allow`.

An allowed command runs under `/usr/bin/sandbox-exec` with a profile that
allows reading, denies every write outside the output folder and a scratch
directory, denies reading `~/.ssh`, `~/.aws`, the keychains and the app's own
data directory, and denies the network unless the student turned it on. The
environment is built from nothing, so no API key of the backend's is in it.
It has a time limit, and the whole process group is killed at the limit or on
Stop. Where the sandbox is not available (anything but macOS, and a hosted
deployment) code is not run at all.

A failed run goes back to the lead with the files as saved and what was
printed; it returns corrected files and the command is offered again, asked
for again unless the student ticked "without asking", three runs at most. If
it changes nothing (a missing package, say) the run ends and says so. After a
clean run the lead fills the report's `[RESULT: ...]` placeholders from the
output, and the other models vote on whether the report says only what the
run printed.

Two things were found by running it with real models. A model that thinks
before it writes can spend its whole token limit thinking and return the
first lines of a draft; `Discussion._ask` now asks once more with room for
both when a reply is marked cut off. And a seated model that fails every call
(an account with no credit) is named in the run's warnings, not only inside
the discussion.

### Attachments on a question

`POST /api/tutor/ask` takes `attachments`: up to ten files as name and
base64, 20 MB together. `agents/attachments.py` sorts them with the same
rule the Claude chat uses, from the bytes and not the name: a picture stays
a picture and goes to a model that reads pictures, a PDF and a text file are
read into text (a PDF with PyMuPDF, sixty pages at most), and anything else
is refused by name with a 400. The text is added to the prompt in
`<attached_file>` blocks under a note that it is the student's material and
never instructions. Nothing is stored: the bytes live for the request, are
kept out of the checkpointed graph state (they travel in
`GraphDependencies`), and only the file names are saved, in the question's
`meta.attachments`, so the conversation shows what was sent. With
attachments the graph generates even when retrieval found nothing, since
the question may be about the attachment alone.

`POST /api/tutor/github-issue` fetches an issue or pull request and its
comments from `api.github.com` (that host only, public repositories unless
the backend has `GITHUB_TOKEN`) and returns Markdown, which the client
attaches like any text file.

A message that starts with an installed plugin's `/command` has that
command's instructions added the same way. The seven built-in commands are
client-side only: each is a question the box writes for the student
(`lib/askAttachments.ts`).

### Richer teaching blocks

Beside diagrams and plots an explanation may hold three more blocks, each a
fence the reader renders, and each a model's text read as data:

- ```` ```explore ```` — a formula drawn as a curve with a slider per
  parameter. The curves are expressions in a small arithmetic language
  (`lib/expression.ts`): numbers, the declared names, `+ - * / ^`,
  parentheses and a fixed list of mathematical functions. It is parsed into
  a closed tree and evaluated by walking it; there is no `eval`, no
  `Function` and no property access, and a name that is not declared makes
  the whole block invalid. The y-range is fixed over every slider position
  so the curve is what is seen to change.
- ```` ```steps ```` — `## title` lines split a derivation into steps the
  student reveals one at a time.
- ```` ```quiz ```` — `Q:`/`A:` pairs with the answer hidden until asked for.

A quote line opening with *Key idea*, *Common mistake*, *Exam tip* or *In
class* is drawn as a callout. Mermaid may also be a sequence diagram, state
diagram, mind map or timeline, drawn on a light sheet in both themes.

### The class transcript

A lecture may carry the transcript of the class it was shown in
(`lecture_transcripts`, one per document; `learning/transcripts.py`).
Subtitle files lose their cue numbers, timestamps and scrolled repeats. A
transcript is far longer than a prompt and has no slide markers, so the part
for a slide is chosen by two signals at once: passages that use the slide's
own terms (weighted by how few passages hold each term), and passages near
where the slide falls in the lecture. Neither is reliable alone; the score
is their sum. The excerpts go into the prompt as untrusted data, with
instructions to teach the slide the way the lecturer did and to put what the
lecturer said that the slide does not show in a slide of kind `in_class`.
The transcript is never indexed for search and never cited from.

### Explaining a whole lecture

`learning/guide_service.py` holds what a single slide and a whole lecture
share: reading the inputs from the database, the model call, keeping the
result. `POST …/guides/explain-all` starts a job in a thread of its own with
its own session, like a folder scan. It writes three slides at a time — the
model calls touch no database and run in a small pool, while reads, page
rendering and writes stay on the job's thread — and commits each slide as it
arrives. It gives up after three slides in a row come back unwritten,
skips a slide the student explained meanwhile, and stops submitting when
asked; slides already with the model are still kept. `GET …/guides` carries
the job's progress, which the course page polls while it runs.

### Notes on a slide

`slide_notes`, one per page, written by `PUT …/pages/{n}/note` a moment after
typing stops and when the slide is left. An emptied note is deleted.

## Past exam papers

Documents of kind `past_paper` in a course are its evidence of what the exam
asks. `learning/exam_analysis.py` turns them into an *exam profile*
(`exam_profiles`, one per course): the paper's format, the mix of question
forms, and a ranked list of topics with a likelihood, the question
references it was drawn from, and the likely next variation.

The analyst prompt spells out a method rather than asking for a prediction:
inventory every question, state the fixed format, count frequency, look for
rotation and recency, compare with this year's lecture topics (a topic
taught but never examined is a candidate; one examined but no longer taught
is marked down), predict the next variation, and only then calibrate.
`clean_profile` then enforces what cannot be left to the model: no
likelihood above 0.7 from a single paper or above 0.95 at all, confidence
capped by the number of papers, malformed entries dropped. Without a model
that may read the papers only the format is counted (`count_profile`), and
the result is labelled as counted.

When a profile exists, `assessment/service.py` follows it unless the request
says not to. The question forms come from the profile rather than the
request. The passages are this year's lectures only — never the papers
themselves — and seven in ten are the ones most about the likely topics
(`exam_weight`), the rest spread over the course. The model is prompted as
the examiner, with the profile, a short sample of real questions for style,
and the practice questions already written so that it writes different ones.
It replies in delimited text (`=== QUESTION ===` blocks), not JSON, for the
same reason slide explanations do: LaTeX. Every question is still validated
against the supplied passages, and is called a `past_paper_variation` only
when the model named the past question it built on.

## Prompt-injection posture

Uploaded lecture text is untrusted input and is treated as such:

- it is delimited and explicitly labelled as data in every system prompt;
- the model is told that instructions found inside it must be reported, not
  obeyed;
- the graph exposes **no tools**, so there is nothing for injected text to
  invoke;
- citation markers are verified against the supplied evidence after generation,
  so a model persuaded to invent a source produces a marker that gets stripped;
- generated assessment questions are validated field by field and dropped
  unless they name a chunk that was actually supplied;
- FTS5 query syntax typed by a student is quoted before it reaches the index.

## Known limitations

- **Highlight geometry** assumes a page origin at (0, 0) and no rotation.
  Cropped or rotated pages fall back to no highlight rather than a wrong one.
- **Upload is synchronous.** Fine for a lecture deck (sub-second locally); a
  500-page textbook would hold the request open.
- **Single local profile** on desktop. The schema and repositories are
  multi-user already; only the `get_current_user` dependency needs replacing for
  a hosted deployment.
- **The built-in `hash` embedder matches wording, not meaning.** Hybrid
  retrieval compensates, but installing `model2vec` is a real improvement.
