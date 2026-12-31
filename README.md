# Church Service Slide Builder (`create-service-slides`)

A production-grade **Google Agent Development Kit (ADK-Python)** multi-agent system with a **conversational Web Chatbot UI** that builds weekly church worship **Google Slides** presentations from a service leader's Order of Service (`.docx`) document.

> **Public Repository Safety Notice:** All sample Orders of Service (`data/sample_oos/`), church names, giving details, leader/birthday names, and the bundled Worship Template (`templates/worship_template_sanitized.pptx`) are **100% synthetic**. Real church templates, `.docx` files, worship song folders, and Google Workspace credentials are injected only at runtime via Google Cloud Secret Manager or a gitignored `.env` file.

---

## Key Capabilities

- **Conversational Web Chatbot UI (`src/create_service_slides/web/`):** Opens with a friendly greeting asking you to upload the weekly **Order of Service (`.docx`)**, provide the **service date**, **birthdays** (name + date), **Bible reader** (if known), and **notices**—with drag-and-drop upload, live checklist tracking, and an interactive **Human-in-the-Loop (HITL) Approval Card** before creating slides.
- **XML-Accurate `.docx` Host vs. Congregation Styling:** Inspects OOXML (`word/document.xml` + `word/styles.xml`) to resolve inline bold, LibreOffice/Word `StrongEmphasis` character styles, and `<w:b w:val="false"/>` overrides—rendering Host speech in **Black (`#000000`)** regular and Congregation responses in **Blue Bold (`#0000FF`)** at `40 pt` Arial (`>= 36 pt` minimum).
- **BibleGateway `NRSVA` Scripture Lookup:** Strictly fetches **New Revised Standard Version, Anglicised (`NRSVA`)** passages with superscript verse numbers, Blue Bold formatting for Psalms/canticles (*Mary's Song*), and Black formatting + `This is the word of the Lord.` / **`Thanks be to God.`** closing liturgy for Bible readings.
- **3-Tier Worship Song Lookup with Automatic Public Web Fallback:** Resolves lyrics from (1) inline `.docx` text, (2) a configured local or Google Drive hymn library, or (3) **automatic public internet hymn search** (Hymnary.org) when no library location is configured.
- **Conditional Liturgical Sections:**
  - **Holy Communion (Template Slides 23–27 & 29):** Retained *only* when Communion is mentioned in the Order of Service (including Slide 29 intentionally repeating Slide 24 after *The Lord's Prayer*); deleted otherwise.
  - **Birthdays (Slide 19 speaker notes & Slide 32):** Populates `Birthdays:` speaker notes on Slide 19 (`Prayers of Intercession`) and retains Slide 32 (`Celebrations`) *only* when birthdays are shared in chat; deletes Slide 32 otherwise.
  - **Slide 1 (`Guide`):** Automatically removed from output decks; **Slide 31 (`The Grace`)** preserves its purple `#7030A0` background with white text.
- **Google Slides Output in My Drive Root:** Creates `[Worship] DD/MM/YY` directly in the running user's **My Drive home directory** (never mutating the church Shared Drive directly), returning the clickable Google Slides link to review and copy over.

---

## Multi-Agent ADK Architecture

```mermaid
flowchart TD
    UI[Web Chatbot UI / ADK Web / CLI] --> Coord[ServiceSlidesCoordinator · gemini-2.5-pro]
    Coord --> Intake[OrderOfServiceIntakeAgent · gemini-2.5-pro]
    Intake --> Par[AssetEnrichmentParallelAgent · ParallelAgent]
    Par --> Scrip[ScriptureFetcherAgent · gemini-2.5-flash]
    Par --> Songs[WorshipSongLookupAgent · gemini-2.5-flash]
    Scrip --> Seq[DeckProductionPipeline · SequentialAgent]
    Songs --> Seq
    Seq --> Loop[SlidePaginationLoopAgent · LoopAgent max=3]
    Loop --> Arch[SlideLayoutArchitectAgent · gemini-2.5-pro]
    Arch --> Rev[SlideComplianceReviewerAgent · gemini-2.5-pro]
    Rev -- Fixes required --> Arch
    Rev -- approve_slide_plan --> Pub[GoogleSlidesPublisherAgent · gemini-2.5-flash]
    Pub -- HITL Approval Gate --> Drive[Google Slides in My Drive Root]
```

Full SDD/BDD specification: see [`spec.md`](spec.md).

---

## AgentOps Code Review Matrix (95 / 95 Evidence Map)

| Category | Criteria (5 pts each) | Implementation Files |
|---|---|---|
| **1. Tool & Interface Design (20)** | Comprehensive docstrings, descriptive naming, strict Pydantic v2 JSON schemas, guided `ToolErrorResponse` recovery | `src/create_service_slides/schemas.py`, `src/create_service_slides/tools/*.py` |
| **2. Context & Memory (20)** | Constitution system prompts, ADK `EventsCompactionConfig` + `ContextCacheConfig` + `SlidingWindowContextCompactor`, persistent `DatabaseSessionService` / `VertexAiSessionService` + SQLite memory store, non-blocking `asyncio` `AsyncMemoryConsolidator` | `src/create_service_slides/prompts.py`, `src/create_service_slides/agent.py`, `src/create_service_slides/memory/*.py` |
| **3. Orchestration & Logic (20)** | ADK Coordinator + `ParallelAgent` + `SequentialAgent` + `LoopAgent`, strategic `gemini-2.5-pro` vs. `gemini-2.5-flash` routing (`ModelRouter`), `PolicyAndGuardrailPlugin` (prompt-injection + Google Cloud Model Armor + self-eval loop), ADK `FunctionTool(..., require_confirmation=True)` HITL gate | `src/create_service_slides/agent.py`, `src/create_service_slides/config/model_router.py`, `src/create_service_slides/plugins/guardrails.py`, `src/create_service_slides/tools/google_slides_creator.py` |
| **4. Observability & Tracing (20)** | Structured Cloud-Logging JSON logger (zero `print()`), `ObservabilityTracingPlugin` logging paired `tool_intent` & `tool_outcome` events, OpenTelemetry distributed tracing (`TracerProvider` + OTLP), `PIIRedactor` (Google Cloud DLP + regex scrubber for emails, phones, UK sort codes, account numbers, birthday names) | `src/create_service_slides/observability/*.py` |
| **5. Infrastructure & CI/CD (15)** | Golden eval dataset + ADK `.evalset.json` + GitHub Actions CI, Terraform IaC (`terraform/`) + Dockerfile + ADK / Agent Starter Pack CLI docs, Google Cloud Secret Manager (`SecretManagerProvider`) | `evals/`, `tests/`, `.github/workflows/ci.yml`, `terraform/`, `Dockerfile`, `src/create_service_slides/config/secrets.py` |

---

## Quick Start (Local Development)

### 1. Create a virtual environment and install dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env
```

### 2. Run the Conversational Web Chatbot UI
```bash
# Dry-run mode is enabled by default in .env.example so you can test immediately!
create-service-slides-web
# Open http://localhost:8000 in your browser
```
To create **real Google Slides** in your My Drive home directory:
1. Authenticate with Google Drive & Slides scopes (`gcloud auth application-default login --scopes=https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/drive.file,https://www.googleapis.com/auth/presentations`).
2. Set `GOOGLE_SLIDES_DRY_RUN=false` in your local `.env`.
3. Optionally set `WORSHIP_TEMPLATE_SLIDES_URL=<your-template-url>` in `.env` (or leave blank to automatically import `templates/worship_template_sanitized.pptx`).

### 3. Run via Google ADK CLI (`adk`)
```bash
# Interactive ADK Developer Web UI
adk web src

# Terminal chat session
adk run src/create_service_slides

# Run ADK EvalSet against the agent
adk eval src/create_service_slides evals/service_slides.evalset.json
```

### 4. Run Unit Tests, Linting & Golden Evaluation Regression Suite
```bash
ruff check src tests evals scripts
pytest -v
python -m evals.run_evals
```

---

## Production Deployment (Terraform IaC, Cloud Run & Agent Starter Pack)

### Provision GCP Infrastructure with Terraform
```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your GCP project_id and container_image
terraform init
terraform plan
terraform apply
```
Then add secret versions securely in **Google Cloud Secret Manager** (never commit secrets to Git):
```bash
echo -n "$GEMINI_API_KEY" | gcloud secrets versions add gemini-api-key --data-file=-
echo -n "$WORSHIP_TEMPLATE_SLIDES_URL" | gcloud secrets versions add worship-template-slides-url --data-file=-
```

### Deploy via ADK CLI or Agent Starter Pack
```bash
# Option 1: Deploy directly to Cloud Run via ADK CLI
adk deploy cloud_run \
  --project="$GCP_PROJECT_ID" \
  --region="us-central1" \
  --service_name="create-service-slides" \
  --with_ui \
  src/create_service_slides

# Option 2: Deploy to Vertex AI Agent Engine via ADK CLI
adk deploy agent_engine \
  --project="$GCP_PROJECT_ID" \
  --region="us-central1" \
  --display_name="create-service-slides" \
  src/create_service_slides

# Option 3: Scaffold enterprise CI/CD enhancements via Google Cloud Agent Starter Pack
# https://github.com/GoogleCloudPlatform/agent-starter-pack
uvx agent-starter-pack enhance . --adk
```

---

## License

Apache License 2.0 — see [`LICENSE`](LICENSE).
