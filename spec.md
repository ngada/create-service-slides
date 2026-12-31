# Specification: Church Service Slide Builder (`create-service-slides`)

> **Development Approach:** Spec-Driven Development (SDD) + Behavior-Driven Development (BDD)  
> **Framework:** Google Agent Development Kit (ADK-Python) + FastAPI Conversational Web UI  
> **Target Quality Bar:** 95 / 95 on the AgentOps Code Review Matrix  
> **Privacy & Safety Policy:** This repository is public. All examples, fixtures, church names, giving/bank details, leader names, birthday samples, and the bundled Worship Template (`templates/worship_template_sanitized.pptx`) are **100% synthetic**. Real church templates (`WORSHIP_TEMPLATE_SLIDES_URL`), Order of Service `.docx` files, worship song folders, and Google Workspace credentials are injected strictly at runtime via local `.env` or Google Cloud Secret Manager and are excluded via `.gitignore`.

---

## 1. Problem Statement & Goal

Preparing weekly church worship slides manually from a service leader's **Order of Service (`.docx`)** is repetitive and error-prone:
- Different service leaders format their `.docx` files inconsistently (inline bold vs. Word/LibreOffice character styles like `StrongEmphasis`, bold section headers mixed with bold congregation responses, seasonal Advent candle liturgy, canticles substituting for Psalms, or multiple Bible readings).
- Every scripture reading and Psalm must be manually looked up on **BibleGateway** in the **New Revised Standard Version, Anglicised (`NRSVA`)** translation and formatted with superscript verse numbers and liturgical responses.
- Worship song lyrics must be pulled from a church worship library—or searched from public hymn sources on the internet when no library path is configured.
- Spoken lines must be color-coded consistently so the congregation knows when to speak (**Blue Bold `#0000FF`**) vs. listen to the host (**Black `#000000`**), while keeping all projected text readable (**≥ 36 pt, target 40 pt**) without overflowing slides.
- Optional sections such as **Holy Communion (Template Slides 23–27 & 29)** and **Birthdays (Template Slide 19 speaker notes + Slide 32)** must be conditionally included based on the week's service.

**Goal:** Build a production-grade **multi-agent ADK-Python system with a conversational Web Chatbot UI** that greets the user, collects the weekly Order of Service (`.docx` upload), service date, birthdays, Bible reader name(s), and notices through natural chat, fetches accurate NRSVA scripture from BibleGateway, resolves worship song lyrics (local/Drive library with automatic public web search fallback), self-validates typography and liturgical compliance, pauses for **Human-in-the-Loop approval** directly in the chat UI, and creates the finished **Google Slides presentation in the running user's Google Drive home directory (My Drive root)**—ready to review and copy/move to the church Shared Drive.

---

## 2. Conversational Web Chatbot Interface & User Experience

### 2.1 Web Chatbot UI (`src/create_service_slides/web/`)
A lightweight, accessible **FastAPI + HTML/CSS/JS** conversational web app (alongside full compatibility with ADK's built-in `adk web` developer UI):
- **Proactive Opening Greeting:** When a new chat session opens, the assistant greets the user automatically:
  > *"Hello! I'm here to help you build the slides for your church service. Can you provide this information for me?*
  > - *Upload the Order of Service (`.docx`)*
  > - *Date of the service (`DD/MM/YY`)*
  > - *Any birthdays to be included (name + date)*
  > - *Bible reader name(s) (if you know already)*
  > - *Any notices for this week"*
- **In-Chat `.docx` File Upload:** Drag-and-drop or file picker inside the chat composer uploads the `.docx` to a temporary session workspace and attaches it to the conversation turn.
- **Multi-Turn Slot Filling:** Uses persistent ADK session state to track which items have already been provided; politely asks follow-up questions if required inputs (`.docx` file or service date) are missing, and accepts "none" / "not yet" gracefully for optional fields (birthdays, Bible reader, notices).
- **Interactive HITL Confirmation Card:** When `create_worship_google_slides_deck` pauses at the Human-in-the-Loop hook, the chat UI renders a structured preview card (deck title, destination `My Drive root`, slide count, Communion included/omitted, Birthdays included/omitted, songs resolved via library vs. web search, and any TODO warnings) with explicit **Approve & Create Slides** and **Request Changes / Cancel** buttons.
- **Result Card:** Displays the clickable `https://docs.google.com/presentation/d/<id>/edit` link (or dry-run inspection view in offline mode) with a reminder to copy/move the finished deck to the church Shared Drive.

### 2.2 Inputs, Template Strategy & Outputs
1. **Inputs (collected via Web Chatbot UI, `adk web`, or CLI):**
   - **Order of Service (`.docx`):** Uploaded via chat UI, local path, or Google Drive file ID/URL.
   - **Service Date (`DD/MM/YY`):** Used for the generated deck title `[Worship] DD/MM/YY`.
   - **Birthdays (optional list of `name` + `date`):** Populated into Slide 19 (`Prayers of Intercession`) speaker notes and conditionally enables Slide 32 (`Celebrations`).
   - **Bible Reader(s) (optional):** Populated into `Read By [READER]` subtitles (defaults to `[READER TBD]` if not yet known).
   - **Weekly Notices (optional):** Populated into Slide 13 (`Notices`; defaults to `[Notices TBD]` if not yet shared).
2. **Worship Template (two seamless modes):**
   - **Sanitized Repo Template (bundled, zero sensitive data):** `templates/worship_template_sanitized.pptx` + `templates/template_blueprint.json` matching the exact 32-slide layout, 4:3 dimensions, colors, and typography with 100% synthetic church placeholders (`Riverside Community Church`, placeholder giving slide). When no live Google Slides template URL is configured, the agent imports this sanitized template into Google Drive as a native Google Slides presentation (`mimeType="application/vnd.google-apps.presentation"`).
   - **Live Church Google Slides Template (runtime config):** Set `WORSHIP_TEMPLATE_SLIDES_URL` via **Google Cloud Secret Manager** or local gitignored `.env`. The agent copies the configured template directly via Google Drive API (`files.copy(..., supportsAllDrives=True)`), preserving real church logos, artwork, and giving slides without any sensitive data ever touching Git.
3. **Primary Output — Google Slides Presentation in My Drive Root:**
   - Created directly in the running user's **My Drive home directory** (omitting `parents` in Drive API `files.copy` / `files.create`) titled `[Worship] DD/MM/YY`.
   - Returns the clickable Google Slides URL so the user can review and manually copy/move it into the church Shared Drive.
   - *(In CI, unit tests, and offline demos without Google OAuth credentials, `DryRunGoogleSlidesBackend` runs the exact same Slides API compiler and records the complete `files.copy` + `presentations.batchUpdate` payload manifest for verification.)*

### 2.3 Explicitly Out of Scope (v1)
- **Direct Shared Drive publishing:** In v1 the agent intentionally writes only to the running user's My Drive root; copying/moving into the church Shared Drive remains a manual user step.
- **Automated Birthday Google Doc scraping:** In v1 birthdays are collected directly via the chatbot conversation rather than scraping an external Google Doc.

---

## 3. Domain & Visual Formatting Rules (Template Constitution)

Derived directly from the 32-slide Worship Template and Slide 1 Guide:

### 3.1 Canvas, Typography & Color Palette
| Rule | Specification |
|---|---|
| **Slide Aspect Ratio** | 4:3 (`10.0 in × 7.5 in` / `9,144,000 × 6,858,000 EMU`) |
| **Font Family** | `Arial` |
| **Minimum Font Size** | **Never smaller than 36 pt**; **target 40 pt** for body liturgy, prayers, Psalms, scripture readings, and song lyrics |
| **Special Font Sizes** | Hymns index & subtitles: `36 pt`; Scripture reader attribution subtitle (`Read By [READER]`): `22 pt`; Giving & *The Grace* title: `58 pt`, body: `48 pt`; Final reading response (`This is the word of the Lord.` / `Thanks be to God.`): `39–40 pt` |
| **Slide Background** | **Solid White (`#FFFFFF`)** for all slides, **except** the closing **The Grace** slide which uses **Purple (`#7030A0`)** background with **White (`#FFFFFF`)** text |
| **Host Spoken Text** | Non-bold in `.docx` → **Black (`#000000`)**, Regular weight, `40 pt` |
| **Congregation Spoken Text** | Bold in `.docx` → **Blue (`#0000FF`)**, **Bold**, `40 pt` |

### 3.2 Intelligent `.docx` Bold & Speaker Resolution
Word and LibreOffice `.docx` files encode bold formatting across multiple layers. Our deterministic XML parser (`parse_order_of_service_docx`) resolves effective bold state per text run in strict priority order:
1. Explicit run `<w:b>` / `<w:b val="false"/>` override
2. Run character style `<w:rStyle>` (e.g., `StrongEmphasis` → bold, unless overridden by `<w:b val="false"/>`)
3. Paragraph style `<w:pStyle>` bold inheritance
4. Ignore formatting noise (whitespace-only bold runs such as bold `\n` or stray bold spaces)

The `OrderOfServiceIntakeAgent` then classifies bold spans into:
- **Structural metadata (NOT rendered as blue congregation speech):** Section headings (`**Call to Worship**`, `**Prayer of Confession**`, `**Notices**`), speaker labels (`**Reader One:**`, `**Congregation:**`), hymn prefixes (`**Hymn: R&S 67 –**`), and stage directions (`*Light the candle*`).
- **Congregation spoken text (rendered as Blue Bold `#0000FF`):** Responsive refrains, congregation paragraphs following a `Congregation:` cue, unison responses embedded at the end of prayers (e.g., `**Amen.**`, `**Thanks be to God, Alleluia.**`), and passages marked `(read together)`.

### 3.3 Scripture Lookup Rules (BibleGateway `NRSVA`)
- **Source:** `https://www.biblegateway.com/passage/?search=<encoded_ref>&version=NRSVA` (**New Revised Standard Version, Anglicised**).
- **Reference parsing:** Supports single ranges (`Mark 13:24-37`), discontiguous verse lists (`Psalm 80:1-7, 17-19`, `Isaiah 61:1-4, 8-11`), multiple Bible readings in a single service (`Isaiah 61:1-4, 8-11` + `Luke 4:16-20`), and canticles substituting for a Psalm (`Mary's song: Luke 1:46-54 (read together)`).
- **Formatting in Google Slides (`updateTextStyle`):**
  - Strip footnotes, cross-reference letters (`[a]`, `[b]`), and editorial subheadings.
  - Format verse numbers with `baselineOffset: "SUPERSCRIPT"`.
  - **Psalm / Unison Canticle:** **Blue Bold (`#0000FF`)**, `40 pt` (matching Template Slide 12).
  - **Bible Readings:** **Black (`#000000`)**, `40 pt`, title `[Book Name] [Chapter:Verse]` + subtitle `Read By [READER]`. On the **final slide** of each reading, append:
    - `This is the word of the Lord.` (Black `#000000`, `39–40 pt`)
    - **`Thanks be to God.`** (Blue Bold `#0000FF`, `39–40 pt`)
- **Offline/CI Cache:** Local cached NRSVA passages (`data/bible_cache/`) enable deterministic offline tests while live runs query BibleGateway over HTTPS.

### 3.4 Worship Song & Hymn Resolution (3-Tier Fallback with Public Web Search)
For each hymn/song in the Order of Service, `search_worship_song_lyrics` resolves lyrics cleanly in priority order:
1. **Tier 1 — Inline `.docx` Lyrics:** If lyrics are already included in the Order of Service (e.g., Advent Chorus *Christ, Be Our Light* + Verse 3), paginate them directly at `40 pt`.
2. **Tier 2 — Configured Hymn Library:** If a local folder (`WORSHIP_SONGS_DIR`, default `data/song_library/` when configured) or Google Drive Worship Folder (`WORSHIP_SONGS_DRIVE_FOLDER_ID`) is provided, search by hymnbook code + number (`R&S 67`, `SSB 126`, `MP 47`, `SB 124`) or fuzzy title match.
3. **Tier 3 — Automatic Public Internet Lyrics Search Fallback:** If **no hymn library location is provided** (or the hymn is not found in the library), automatically search public hymn repositories on the internet (e.g., **Hymnary.org** `https://hymnary.org/search?qu=<title>` and public-domain hymn text pages) over HTTPS, extract clean stanza-by-stanza verses formatted for `40 pt` projection (4–6 lines per slide), and record the `source_url` and `source_tier: "web_search"` in the generation report.
4. **Guided Fallback:** If a song cannot be found online (or is access-restricted / offline), return structured `recovery_instructions` with closest title matches and insert a flagged `[TODO: Insert lyrics manually]` slide rather than failing the deck build.

### 3.5 Template Slide Mapping & Conditional Rules
The agent follows the **exact sequence** of the weekly `.docx` while cloning and transforming the 32-slide Worship Template:

| Template Ref | Section / Blueprint | Generation Rule |
|---|---|---|
| Slide 1 | `Guide` | **Deleted** from generated deck (enforced as agent system constitution) |
| Slide 2 | `Hymns for today` | Populated with every hymn/song from the `.docx` (`[Hymnbook & No.]  [Title]`, `36 pt`) |
| Slide 3 | Welcome Cover | Retained from template (`Welcome to [Church Name] Service` / `The service will begin shortly`) |
| Slide 4 | `Greetings and Welcome` | Retained divider (plus optional welcome theme lines if present in `.docx`) |
| Slides 5–6 | `Call to Worship` | Title + auto-paginated responsive Host (Black) / Congregation (Blue Bold) slides |
| Slide 7 | `Song` / Hymn | Cloned/inserted at each song's exact position in OoS: Title slide (`Song` / `[Name]` / `[Number]`) + lyrics slides from Tier 1 (inline), Tier 2 (hymn library), or Tier 3 (public web search) |
| Slide 8 | `Opening Prayer` / `Prayer of Adoration & Confession` | Section title + auto-paginated prayer slides (Black / Blue Bold) |
| Slide 9 | `Assurance of Pardon` | Populated from OoS (including Blue Bold congregation response when present) |
| Slide 10 | `Sharing of Christ's Peace` / `Lighting a Candle` | Standard slide OR seasonal Advent Candle reading (Reader One / Congregation / Reader Two + chorus) when present in `.docx` |
| Slide 11 | `Prayers for the congregation` | Retained if part of the service |
| Slide 12 | `Psalm` (or Canticle) | Title (`Psalm XX` or `Mary's Song: Luke 1:46–54`) + NRSVA superscript verses in Blue Bold `40 pt` |
| Slide 13 | `Notices` | Populated with notices shared by the user in chat (otherwise `[Notices TBD]`) |
| Slide 14 | `Listening for God's Word` | Retained section divider with Bible artwork |
| Slides 15–16 | Scripture Reading(s) | Auto-paginated NRSVA slides (Black `40 pt`, superscript verses, `Read By [READER]` from user chat or `[READER TBD]`), ending with `This is the word of the Lord.` / **`Thanks be to God.`** |
| Slide 17 | `Sermon` | `Sermon: "[Sermon Title]"` populated from `.docx` |
| Slide 18 | `Musical Interlude` | Included if present in `.docx` |
| **Slide 19** | **`Prayers of Intercession` (with Birthdays Notes)** | Retained section slide; if the user provides birthdays (`name + date`), populates the **speaker notes** (`Birthdays:\n- Name (Date)`) per Slide 1 Guide! |
| Slides 20–22 | `Offertory & Dedication` / Giving / `Offertory Prayer` | Offertory divider + template Giving slide (synthetic in repo, preserved verbatim when cloning user's real Drive template) + Offertory Prayer slides populated from `.docx` |
| **Slides 23–27 & 29** | **Holy Communion (CONDITIONAL)** | **ONLY retained if `.docx` mentions Communion / Holy Communion / Lord's Supper / Eucharist / Breaking of Bread.** On Communion Sundays, keep **all** Communion slides—including Slide 29 (`INVITATION / INSTITUTION NARRATIVE, THANKSGIVING / SHARING OF BREAD AND WINE`), which intentionally repeats Slide 24 after *The Lord's Prayer* to follow the liturgical return to Sharing of Bread and Wine. On non-Communion Sundays, **delete** Slides 23–27 and Slide 29 via `deleteObject`. |
| Slide 28 | `The Lord's Prayer` | Positioned according to its **actual order** in the `.docx` (mid-service or late-service) |
| Slide 30 | `Commission & Blessing` / `Benediction` | Section divider + Benediction text from `.docx` (Host Black, **`Amen.`** Blue Bold) |
| Slide 31 | `The Grace` | Retained Purple `#7030A0` background, White `#FFFFFF` text (`58 pt` title, `48 pt` bold body) |
| **Slide 32** | **`Celebrations / Happy Birthday` (CONDITIONAL)** | **Retained ONLY when the user provides birthdays in chat** (populating birthday names/dates in speaker notes and optional slide text). **Deleted** via `deleteObject` when no birthdays are included for the week. |

### 3.6 Auto-Pagination & Readability Guardrail
To guarantee **font size ≥ 36 pt (target 40 pt)** without text overflow:
- Body slides follow a strict character/line budget calibrated for `Arial 40 pt` on a 4:3 Google Slide (`~6–8 wrapped lines / 260–320 chars`), splitting only at stanza, sentence, or verse boundaries.
- Responsive lines keep `[Host → Congregation]` pairs together on the same slide whenever they fit within the budget.

---

## 4. Multi-Agent Architecture (ADK-Python)

```
Conversational Web Chatbot UI (FastAPI) / ADK Web / CLI
  • Greets user, collects .docx upload, service date, birthdays, reader, notices
  • Renders interactive HITL Approval Card before Google Drive write
        │
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ ServiceSlidesCoordinator (Root LlmAgent · gemini-2.5-pro)               │
│  Plugins: PolicyAndGuardrailPlugin + ObservabilityTracingPlugin         │
│  Memory:  DatabaseSessionService + AsyncMemoryConsolidator              │
│  Context: EventsCompactionConfig + ContextCacheConfig                   │
└──────────┬───────────────────────────────┬──────────────────────────────┘
           │                               │
           ▼                               ▼
┌────────────────────────────┐   ┌────────────────────────────────────────┐
│ 1. OrderOfServiceIntake    │   │ 2. AssetEnrichmentParallelAgent        │
│    (LlmAgent · 2.5-pro)    │──▶│    (ParallelAgent)                     │
│  • parse_order_of_service  │   │  ├─ ScriptureFetcherAgent (2.5-flash)  │
│  • bold → Host/Congregation│   │  │   • fetch_biblegateway_nrsva_passage│
│  • Communion flag detection│   │  └─ WorshipSongLookupAgent (2.5-flash) │
└────────────────────────────┘   │      • search_worship_song_lyrics      │
                                 │        (Inline -> Library -> Web)      │
                                 └──────────────────┬─────────────────────┘
                                                    │
                                                    ▼
                    ┌─────────────────────────────────────────────────────┐
                    │ 3. DeckProductionPipeline (SequentialAgent)         │
                    │  ├─ SlidePaginationLoopAgent (LoopAgent, max=3)     │
                    │  │   ├─ SlideLayoutArchitectAgent (2.5-pro)         │
                    │  │   └─ SlideComplianceReviewerAgent (2.5-pro)      │
                    │  │       • validate_slide_deck_compliance           │
                    │  │       • approve_slide_plan (escalate=True)       │
                    │  └─ GoogleSlidesPublisherAgent (2.5-flash)          │
                    │      • compile_google_slides_batch_requests         │
                    │      • create_worship_google_slides_deck [HITL GATE]│
                    └─────────────────────────────────────────────────────┘
```

### Strategic Model Routing
| Agent | Model | Rationale |
|---|---|---|
| `ServiceSlidesCoordinator` | `gemini-2.5-pro` | Friendly multi-turn chatbot intake, slot filling, clarification, orchestration |
| `OrderOfServiceIntakeAgent` | `gemini-2.5-pro` | Disambiguating bold headers vs. congregation speech & liturgical structure |
| `ScriptureFetcherAgent` | `gemini-2.5-flash` | Fast, deterministic BibleGateway NRSVA retrieval & verse structuring |
| `WorshipSongLookupAgent` | `gemini-2.5-flash` | Fast 3-tier hymn lookup (inline, local/Drive library, or public web search) & hymn index assembly |
| `SlideLayoutArchitectAgent` | `gemini-2.5-pro` | Thoughtful slide pagination, responsive pairing, birthday notes & template sequencing |
| `SlideComplianceReviewerAgent` | `gemini-2.5-pro` | Strict self-evaluation of typography, colors, NRSVA, Communion & Birthday rules |
| `GoogleSlidesPublisherAgent` | `gemini-2.5-flash` | Deterministic Slides API request compilation & HITL-gated My Drive creation |

---

## 5. Tool Contracts & Guided Error Handling

All tools live in `src/create_service_slides/tools/`, use descriptive domain names, comprehensive Google-style docstrings, strict **Pydantic v2** input/output schemas, and return structured `ToolErrorResponse` objects with actionable `recovery_instructions` instead of crashing:

1. **`parse_order_of_service_docx(input: ParseOrderOfServiceInput) -> ParseOrderOfServiceOutput`**
   - Parses `.docx` XML directly (resolving `<w:b>`, `<w:rStyle>` such as `StrongEmphasis`, and `<w:pStyle>` inheritance) from uploaded files, local paths, or Google Drive IDs.
   - *Guided error:* Missing file, invalid `.docx`, or permission error returns clear `recovery_instructions` asking the user to upload a valid `.docx` file.
2. **`fetch_biblegateway_nrsva_passage(input: FetchScriptureInput) -> FetchScriptureOutput`**
   - Queries `https://www.biblegateway.com/passage/?search=<ref>&version=NRSVA` (with deterministic cache fallback in `data/bible_cache/`), returning structured verses (`verse_number`, `text`), canonical reference, and source URL.
   - *Guided error:* Misspelled book name (e.g., `"Isiah"` → suggests `"Isaiah"`) or out-of-range chapter/verse returns `recovery_instructions` and `suggested_alternatives`.
3. **`search_worship_song_lyrics(input: SearchSongLyricsInput) -> SearchSongLyricsOutput`**
   - Resolves song lyrics across 3 tiers: (1) inline `.docx` lyrics, (2) configured local/Drive hymn library (exact code+number or fuzzy title match), and (3) **automatic public web search fallback** (e.g., Hymnary.org / public hymn sources) when no library location is configured or the hymn isn't in the library.
   - *Guided error:* If all tiers fail or web search is unavailable/blocked, returns closest fuzzy candidates + `recovery_instructions` advising user confirmation or insertion of a flagged `[TODO: Insert lyrics]` slide.
4. **`validate_slide_deck_compliance(input: ValidateDeckInput) -> ComplianceReportOutput`**
   - Deterministic self-eval auditor checking every planned slide: font size ≥ 36 pt, white background (except `#7030A0` on *The Grace*), `#0000FF` bold congregation / `#000000` host color encoding, `NRSVA` scripture version, Communion slides 23–27 & 29 included **iff** `has_communion == True`, Birthday Slide 32 & Slide 19 notes populated **iff** `birthdays` provided, Slide 1 (`Guide`) excluded, and line-count overflow bounds.
5. **`compile_google_slides_batch_requests(input: CompileSlidesInput) -> CompiledSlidesPlanOutput`**
   - Translates the approved `SlideDeckSpec` into exact Google Slides API v1 `presentations.batchUpdate` requests (`deleteObject` for Slide 1, Communion Slides 23–27 & 29 when omitted, and Slide 32 when no birthdays; speaker notes updates on Slide 19 & Slide 32 when birthdays are present; `duplicateObject` / `createSlide` for paginated readings/prayers/songs; `insertText` + `updateTextStyle` with exact RGB `{blue: 1.0}` / `{}` and `baselineOffset: "SUPERSCRIPT"` for verse numbers).
6. **`create_worship_google_slides_deck(input: CreateGoogleSlidesInput) -> CreateGoogleSlidesOutput` *(HITL Confirmation Required)***
   - Protected by ADK `FunctionTool(..., require_confirmation=True)` so execution **always pauses for explicit human confirmation** (rendered as an interactive Approval Card in the Web Chatbot UI) showing the deck title (`[Worship] DD/MM/YY`), destination (`My Drive root`), template source, slide count, Communion status, Birthdays status, song lookup sources, and any TODO warnings.
   - Upon approval: copies/imports the template into the running user's **My Drive root**, applies `presentations.batchUpdate`, and returns the clickable Google Slides URL (or executes `DryRunGoogleSlidesBackend` in CI/tests).

---

## 6. AgentOps Code Review Matrix (95 / 95 Traceability)

| # | Category | Criterion (5 pts each) | Concrete Implementation Evidence |
|---|---|---|---|
| 1 | Tool & Interface | Comprehensive Tool Docstrings | Google-style docstrings on all 6 tools (`tools/*.py`) documenting purpose, parameters, return schemas, and recovery behavior |
| 2 | Tool & Interface | Descriptive Naming | Domain-specific names (`parse_order_of_service_docx`, `fetch_biblegateway_nrsva_passage`, `search_worship_song_lyrics`, `validate_slide_deck_compliance`, `compile_google_slides_batch_requests`, `create_worship_google_slides_deck`) |
| 3 | Tool & Interface | Explicit JSON Schemas | Strict Pydantic v2 `BaseModel` schemas (`schemas.py`) for every tool input, output, `SlideDeckSpec`, birthday entry, and Slides API batch plan |
| 4 | Tool & Interface | Guided Error Handling | Unified `ToolErrorResponse` (`error_code`, `message`, `recovery_instructions`, `suggested_alternatives`) returned to the LLM on recoverable failures |
| 5 | Context & Memory | Robust System Instructions | Centralized constitution prompts (`prompts.py`) enforcing chatbot greeting & intake flow, typography (≥36pt / 40pt), Host-Black / Congregation-Blue rules, NRSVA accuracy, Communion/Birthday logic, and safety constraints |
| 6 | Context & Memory | History Compaction | ADK `App` configured with `EventsCompactionConfig` + `ContextCacheConfig` + sliding-window token guard (`agent.py`) |
| 7 | Context & Memory | Persistent Session State | Persistent `DatabaseSessionService` (SQLite locally / Cloud SQL or Vertex AI Session Service via env var) powering multi-turn chatbot state + persistent Church Memory Store (`memory/store.py`) tracking past hymns & preferences |
| 8 | Context & Memory | Async Memory Operations | Background `asyncio.create_task` `AsyncMemoryConsolidator` (`memory/async_consolidator.py`) persisting weekly hymn rotation and anonymized service summaries asynchronously without blocking chat |
| 9 | Orchestration | Multi-Agent Patterns | ADK Coordinator + `ParallelAgent` (Scripture + Songs) + `SequentialAgent` + `LoopAgent` (Layout ↔ Compliance Reviewer) |
| 10 | Orchestration | Strategic Model Routing | `config/model_router.py` routing `gemini-2.5-pro` to coordination/intake/layout/review and `gemini-2.5-flash` to scripture/song lookup & Slides publishing |
| 11 | Orchestration | Guardrails & Policy Plugins | ADK `PolicyAndGuardrailPlugin` (`plugins/guardrails.py`) with prompt-injection screening, optional Google Cloud Model Armor API integration, + `SlideComplianceReviewerAgent` self-eval loop |
| 12 | Orchestration | Human-in-the-Loop Hooks | ADK `require_confirmation=True` / `ToolConfirmation` pause gate on `create_worship_google_slides_deck`, surfaced as an interactive Approve/Cancel card in the Web Chatbot UI |
| 13 | Observability | Structured JSON Logging | `observability/logging.py` with `JsonFormatter` emitting Cloud Logging-compatible JSON (`severity`, `trace_id`, `span_id`, `agent_name`, `event_type`); zero `print()` calls |
| 14 | Observability | Intent vs. Outcome Capture | `observability/plugin.py` logging paired `tool_intent` (pre-execution with redacted args) and `tool_outcome` (post-execution + `latency_ms` + status) events |
| 15 | Observability | Distributed Tracing | `observability/tracing.py` with OpenTelemetry `TracerProvider`, spans across FastAPI chat request → coordinator → sub-agents → tools, and Cloud Trace / OTLP exporter |
| 16 | Observability | PII Redaction | `observability/pii_redactor.py` using Google Cloud DLP API (when enabled) + regex fallback scrubbing emails, phones, UK bank sort codes (`XX-XX-XX`), account numbers, and personal birthday/prayer names before logging and memory persistence |
| 17 | Infra & CI/CD | Automated Evaluation Suites | Golden eval dataset (`evals/golden_dataset.json`, `evals/service_slides.evalset.json`) + `pytest` & `adk eval` suite executed automatically in `.github/workflows/ci.yml` |
| 18 | Infra & CI/CD | Infrastructure as Code | `terraform/` (`versions.tf`, `variables.tf`, `main.tf`, `outputs.tf`) provisioning GCP APIs, least-privilege IAM, Secret Manager, Cloud Trace/DLP, and Cloud Run (hosting the Web Chatbot UI + ADK backend) + documented `adk` & `agent-starter-pack` CLI commands in `README.md` |
| 19 | Infra & CI/CD | Secure Secret Management | `config/secrets.py` loading API keys, OAuth/Service Account credentials, and `WORSHIP_TEMPLATE_SLIDES_URL` via Google Cloud Secret Manager (`google-cloud-secret-manager`) with `.env` fallback, `.env.example`, and strict `.gitignore` |

---

## 7. Behavior-Driven Development (BDD) Acceptance Scenarios

### Scenario 1: Conversational Web Chatbot Onboarding & Slot Filling
- **Given** a user opens the Web Chatbot UI to start a new session
- **When** the session initializes
- **Then** the chatbot greets the user asking for: (1) uploaded Order of Service `.docx`, (2) service date, (3) birthdays, (4) Bible reader (if known), and (5) notices; accepts file upload + multi-turn replies; and remembers all provided values in persistent session state before launching the slide pipeline

### Scenario 2: Standard Non-Communion Sunday Service (No Birthdays)
- **Given** a `.docx` Order of Service containing a responsive Call to Worship (with `StrongEmphasis` congregation lines), Opening Prayer, 4 hymns, Psalm `80:1-7, 17-19`, Scripture Reading `Mark 13:24-37`, Sermon title, Offertory Prayer, and Benediction, with **no mention of Communion** and **no birthdays**
- **When** the agent compiles and creates the Google Slides deck
- **Then**:
  - Destination is the running user's **My Drive root** titled `[Worship] DD/MM/YY`
  - `deleteObject` removes Slide 1 (`Guide`), Communion Slides 23–27 & 29, and Birthday Slide 32
  - Host text is Black `#000000` `40 pt`; congregation text (including `StrongEmphasis` refrains and trailing `**Amen.**`) is Blue Bold `#0000FF` `40 pt`
  - Psalm and Scripture passages render in **NRSVA** with `SUPERSCRIPT` verses and standard closing responses
  - **The Grace** retains its Purple `#7030A0` background with white text

### Scenario 3: Service with Birthdays & Multi-Reading Advent Flow
- **Given** a `.docx` Order of Service with two Bible readings (`Isaiah 61:1-4, 8-11` and `Luke 4:16-20`), *Mary's Song* (`Luke 1:46-54`) in place of a Psalm, inline chorus lyrics, *The Lord's Prayer* after Assurance, plus user-supplied birthdays (`Alex Smith - 13 Dec`, `Jordan Lee - 15 Dec`), Bible reader (`Sam Patel`), and 2 notices
- **When** the agent compiles the Google Slides deck
- **Then** Slide 19 (`Prayers of Intercession`) speaker notes include `Birthdays:` with both names and dates, Slide 32 (`Celebrations`) is **retained** with birthday notes, Slide 13 (`Notices`) contains the 2 notices, scripture headers show `Read By Sam Patel`, and zero personal birthday names leak into structured logs or long-term memory

### Scenario 4: Automatic Public Web Search Fallback for Hymn Lyrics
- **Given** no local or Google Drive hymn library path is configured (or a requested hymn is absent from the library)
- **When** `search_worship_song_lyrics` runs for a public hymn (e.g., `"Holy, Holy, Holy"` or `"Joy to the World"`)
- **Then** the tool automatically falls back to searching public hymn sources on the internet, returns clean paginated stanza lyrics with `source_tier: "web_search"` and `source_url`, and falls back to guided recovery + `[TODO: Insert lyrics]` placeholder only if unavailable

### Scenario 5: Communion Sunday Conditional Inclusion
- **Given** a `.docx` Order of Service mentioning **Holy Communion** (or **Lord's Supper**)
- **When** the agent compiles the Google Slides deck
- **Then** Communion Slides 23–27 **and** Slide 29 (intentional repeat after *The Lord's Prayer* returning to Sharing of Bread and Wine) are all **retained** with exact Black/Blue Bold `40 pt` styling

### Scenario 6: PII Redaction & Human-in-the-Loop Approval Gate
- **Given** a validated Google Slides plan compiled from inputs containing emails, phone numbers, bank sort codes (`12-34-56`), account numbers (`12345678`), or member birthday names
- **When** `GoogleSlidesPublisherAgent` logs telemetry, triggers async memory consolidation, and invokes `create_worship_google_slides_deck`
- **Then** zero raw PII appears in structured JSON logs or persisted memory records, AND execution pauses at the HITL confirmation card in the Web Chatbot UI until the user clicks **Approve & Create Slides**

---

## 8. Repository Layout (Root Project)

```text
create-service-slides/
├── README.md                          # Architecture, Web Chatbot UI, ADK & Agent Starter Pack CLI docs
├── spec.md                            # This SDD/BDD specification
├── pyproject.toml                     # Python packaging, dependencies, ruff/pytest config
├── Dockerfile                         # Container image for Cloud Run deployment of Web UI + ADK agent
├── .env.example                       # Non-secret environment variable template
├── .gitignore                         # Ignores .env, OAuth tokens, uploaded files, real church data
├── .github/
│   └── workflows/
│       └── ci.yml                     # Lint, unit tests, golden eval regression suite
├── templates/
│   ├── worship_template_sanitized.pptx# 100% synthetic 32-slide Worship Template (zero PII)
│   └── template_blueprint.json        # Machine-readable slide IDs, slots, colors & typography
├── src/
│   └── create_service_slides/
│       ├── __init__.py
│       ├── agent.py                   # ADK App, Root Coordinator, Parallel/Sequential/Loop agents
│       ├── prompts.py                 # System constitutions & chatbot intake prompt
│       ├── schemas.py                 # Strict Pydantic v2 I/O, Birthdays, SlideDeckSpec & Slides batch models
│       ├── web/
│       │   ├── app.py                 # FastAPI backend: /api/chat, /api/upload, /api/confirm, /health
│       │   └── static/
│       │       ├── index.html         # Clean conversational chatbot UI with .docx upload & HITL card
│       │       ├── styles.css
│       │       └── app.js
│       ├── config/
│       │   ├── settings.py            # Runtime settings & Secret Manager / env bindings
│       │   ├── secrets.py             # Google Cloud Secret Manager + env fallback
│       │   └── model_router.py        # Strategic Pro vs. Flash model routing
│       ├── tools/
│       │   ├── docx_parser.py         # XML-accurate .docx parser (resolves StrongEmphasis/styles)
│       │   ├── bible_gateway.py       # BibleGateway NRSVA fetcher + offline fixture cache
│       │   ├── song_library.py        # 3-tier hymn lookup: Inline -> Local/Drive Library -> Public Web Search
│       │   ├── compliance_validator.py# Deterministic slide constitution auditor
│       │   ├── google_slides_compiler.py # Compiles SlideDeckSpec -> Google Slides batchUpdate JSON
│       │   └── google_slides_creator.py  # HITL-gated My Drive copy/import + Slides API executor
│       ├── memory/
│       │   ├── store.py               # Persistent SQLite / Vertex AI session & memory store
│       │   └── async_consolidator.py  # Background asyncio memory consolidation
│       ├── plugins/
│       │   └── guardrails.py          # Policy & Model Armor guardrail ADK plugin
│       └── observability/
│           ├── logging.py             # Structured JSON logger (zero print())
│           ├── pii_redactor.py        # Cloud DLP + regex PII scrubber (incl. birthday/prayer names)
│           ├── tracing.py             # OpenTelemetry distributed tracing setup
│           └── plugin.py              # Intent-before-action & Outcome-after-action ADK plugin
├── data/
│   ├── sample_oos/                    # 100% synthetic .docx sample Orders of Service
│   ├── song_library/                  # Optional public-domain hymn fixtures
│   └── bible_cache/                   # Cached NRSVA passages for deterministic offline tests
├── evals/
│   ├── golden_dataset.json            # Regression evaluation scenarios & expected invariants
│   └── service_slides.evalset.json    # ADK evalset format for `adk eval`
├── tests/
│   ├── test_docx_parser.py
│   ├── test_bible_gateway.py
│   ├── test_song_library_and_web_fallback.py
│   ├── test_compliance_and_slides_compiler.py
│   ├── test_web_chatbot_api.py
│   ├── test_pii_and_observability.py
│   ├── test_memory_and_guardrails.py
│   └── test_golden_evals.py
└── terraform/
    ├── versions.tf
    ├── variables.tf
    ├── main.tf                        # GCP APIs, IAM, Secret Manager, Cloud Trace/DLP, Cloud Run
    └── outputs.tf
```

---

## 9. Confirmed Defaults

1. **Slide 1 (`Guide`):** Automatically deleted from generated weekly Google Slides decks so output is projection-ready.
2. **Slide 19 (`Prayers of Intercession`) & Slide 32 (`Celebrations`):** Birthdays collected in the chatbot populate Slide 19 speaker notes (`Birthdays:`) and retain Slide 32; when no birthdays are provided, Slide 32 is deleted.
3. **Slides 23–27 & Slide 29 (Holy Communion):** All 6 slides—including Slide 29 repeating Slide 24 after *The Lord's Prayer*—are **retained** on Communion Sundays and **deleted** on non-Communion Sundays.
4. **Slide 28 (`The Lord's Prayer`):** Retained as a clean title slide positioned at its exact sequence in the `.docx`.
5. **Hymn lyrics lookup:** Inline `.docx` lyrics → configured local/Drive hymn library → **automatic public internet search fallback** (Hymnary.org / public hymn sources) when no library location is configured or the song is missing.
6. **Sanitized bundled template:** Generated programmatically with 100% synthetic church placeholders so the public repository contains zero sensitive data, while still supporting your real church template via `WORSHIP_TEMPLATE_SLIDES_URL` in a local `.env` or Secret Manager.
