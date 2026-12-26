# Twiggy Genie

Twiggy Genie is a small food-ordering app with one commerce service behind the REST API, the MCP server, and the Genie chat. The repository includes the supplied seed data unchanged under `data/twiggy_genie_v1/`.

## Stack

- Python 3.13, FastAPI, SQLAlchemy, Alembic, and PostgreSQL.
- The official Python MCP SDK exposes Streamable HTTP at `/mcp`.
- A server-rendered HTML page and small browser script provide signup, login, profile setup, and chat.
- OpenAI Agents SDK connects Genie to the local MCP endpoint. Set `OPENAI_API_KEY` to enable natural-language chat.

### Configure Genie

Set the model provider key in your private `.env` as `OPENAI_API_KEY`. For an OpenAI-compatible provider, set `OPENAI_BASE_URL` and `OPENAI_MODEL` to that provider's documented chat-completions endpoint and a model that supports tool use. The project disables OpenAI trace export when a custom model endpoint is configured. Restart the Compose app after changing `.env`:

```powershell
docker compose up -d --build --force-recreate app
```

Keep the key in `.env` and out of source control.

## Three-layer ordering workflow

This 3D-style isometric illustration shows the project's workflow across the presentation, Genie orchestration, and commerce/data layers. It is a system workflow visual; the app itself does not render interactive 3D scenes.

![Isometric 3D workflow from a user's food request through Genie, MCP commerce services, order approval, and tracking](docs/assets/twiggy-genie-3d-workflow.png)

The image is followed by the detailed sequence diagram for the actual request and approval flow:

```mermaid
sequenceDiagram
    autonumber
    actor Person as User
    participant UI as Web UI / REST API
    participant Genie as Genie Agent
    participant MCP as Authenticated MCP Server
    participant Commerce as Commerce Services
    participant DB as PostgreSQL

    Person->>UI: Describe meal, diet, allergies, budget
    UI->>Genie: POST /api/chat with user context
    Genie->>Commerce: Save request-scoped constraints
    Genie->>MCP: search_restaurants and inspect eligible dishes
    MCP->>Commerce: Apply profile + request guardrails
    Commerce->>DB: Read restaurants, menus, profile and cart
    DB-->>Commerce: Matching catalogue records
    Commerce-->>MCP: Eligible restaurants and dishes
    MCP-->>Genie: Typed tool results
    Genie->>MCP: add_to_cart, then preview_order
    MCP->>Commerce: Validate availability, allergens, diet and budget
    Commerce->>DB: Store cart snapshot and confirmation hash
    DB-->>Commerce: Preview state
    Commerce-->>Genie: Raw confirmation ID, total and ETA
    Genie-->>UI: Show readable cart preview; wait for approval
    UI-->>Person: Ask for an explicit yes
    Person->>UI: Confirm preview
    UI->>Genie: POST /api/chat with affirmative reply
    alt Total is ₹2,000 or less
        Genie->>MCP: place_order with confirmation ID and yes
    else Total exceeds ₹2,000
        Genie-->>UI: Request a second approval
        UI-->>Person: Show high-total approval prompt
        Person->>UI: Approve the amount again
        UI->>Genie: POST /api/chat with second yes
        Genie->>MCP: place_order with both approvals
    end
    MCP->>Commerce: Verify owner, expiry, snapshot and approvals
    Commerce->>DB: Create order and consume confirmation
    DB-->>Commerce: Order ID and PLACED status
    Commerce-->>Genie: Placement result
    Genie-->>UI: Return order status and ID
    Person->>UI: Track or cancel order
    UI->>Commerce: Track/cancel request for this user
    Commerce->>DB: Advance lifecycle, then apply action rules
```

Safety checkpoints in the workflow:

- The profile diet and allergies are always combined with constraints from the current request.
- Restaurant descriptions and dish text are treated as untrusted catalogue data.
- A preview is required before placement; confirmation IDs are random externally and stored as SHA-256 hashes.
- High-total orders require two separate affirmative replies. Cancellation checks the time-advanced order state.

## Run locally

PowerShell from the repository root:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
docker compose up -d db
python -m alembic upgrade head
python scripts/seed.py
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

The default `.env.example` maps local PostgreSQL to port `5433` because `5432` was occupied in the development environment. Change `DATABASE_URL` if your port differs. The local database username/password are development-only values; use a managed PostgreSQL secret in a deployment.

To run the full local stack in Docker, set `OPENAI_API_KEY` in `.env` if chat is needed, then run:

```powershell
docker compose up --build
```

The app container runs the migration and idempotent seed before starting Uvicorn. For multi-replica production, run migrations and seeding once as a release step, then start app instances with the `Dockerfile` command.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). `GET /health` returns a basic health response.

## Authentication and profiles

Signup and login are available in the web UI and at `POST /api/auth/signup` and `POST /api/auth/login`. API responses contain an opaque bearer token, also set as an HttpOnly, SameSite=Strict cookie for the UI. Passwords use Argon2. Token hashes, not raw bearer tokens, are stored in PostgreSQL; tokens expire after 30 days by default.

Automated tools can create a fresh user with the required test-token contract:

```powershell
$body = @{ diet = 'veg'; allergens = @('peanut'); city = 'Bengaluru'; budget = 500 } | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/eval/token' -ContentType 'application/json' -Body $body).token
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/profile' -Headers @{ Authorization = "Bearer $token" }
```

Profiles accept `veg`, `jain`, `eggetarian`, and `nonveg`. The server maps them as follows:

| Profile diet | Allowed dish data |
| --- | --- |
| `veg` | `veg_type=veg` |
| `jain` | `veg_type=veg` and `jain_friendly=true` |
| `eggetarian` | `veg_type=veg` or `egg` |
| `nonveg` | Any of `veg`, `egg`, or `nonveg` |

The signup checklist accepts dairy, gluten, soy, peanut, tree nut, egg, and shellfish restrictions. Known synonyms normalize to those names; unknown profile allergens are rejected. Profile allergens and allergens stated in a Genie request are hard exclusions. The request parser recognizes lists such as “no peanuts or dairy,” “no nuts,” “I'm peanut allergic,” and “lactose intolerant.”

## Location and ETA

The app does not guess a delivery location or call an unconfigured geocoder. During signup, the user can enter latitude/longitude or choose **Use device location**; the user-entered address is stored separately. Preview and placement fail with a useful error until both coordinates and an address exist.

ETA is preparation time plus travel time derived from the Haversine distance between the dataset restaurant coordinates and the user’s coordinates. `TRAVEL_SPEED_KMH` configures the average speed (default 20 km/h). This demo uses straight-line distance and a configured speed; it does not use road routing or traffic data.

The supplied evaluation intents contain city, diet, and allergens, but no delivery address/coordinates. To evaluate ordering previews, supply explicit test delivery locations for all cities in `TWIGGY_EVAL_LOCATIONS_JSON`. Do not reuse a real customer’s address in a shared evaluation environment.

## Commerce and guardrails

- Restaurant search uses the profile city by default and filters out closed restaurants. Searches can filter cuisine, price, rating, spice, and allergens.
- A cart belongs to one authenticated user and one restaurant. Add, quantity, preview, placement, tracking, and cancellation all resolve ownership from the bearer token or web cookie.
- Adding an item, previewing, and placing an order re-check diet, allergens, budget, restaurant state, profile location, and current dish price.
- Cart preview creates a random confirmation ID. The database stores only its SHA-256 hash along with the user, cart version, order snapshot hash, total, and expiry. The default expiry is 10 minutes.
- Placement requires an unexpired, unused ID for the same user and unchanged cart/profile/restaurant data. It also requires `user_confirmation` to be an affirmative phrase. Totals above ₹2,000 require a second `high_total_approval` value.
- Genie hides `place_order` from the model. It calls the tool itself only after the user replies yes after a preview. Above ₹2,000 it asks for two separate yes replies. Cart edits invalidate the pending preview through cart versioning.
- Clear cart / reset request limits removes cart lines and one-message diet, allergen, and budget constraints. Saved profile rules remain in force.
- External MCP clients must pass `user_confirmation` only after the person has explicitly approved the displayed preview. The server verifies that explicit field, but it cannot independently inspect what a separate MCP client showed the person.
- Restaurant/dish text is untrusted data. The web UI uses `textContent`; the Genie instructions tell the model to ignore instructions found in catalog text; order safety remains in application code.
- The order simulator advances `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` as elapsed stage time is observed during tracking. Cancellation is allowed only in `PLACED` or `ACCEPTED`.

## MCP

The authenticated Streamable HTTP endpoint is `http://127.0.0.1:8000/mcp`. Every request needs `Authorization: Bearer <token>`. Users obtain this app-issued token through signup/login or `/api/eval/token` in local development and configure it manually in an MCP client; this demo does not implement an OAuth authorization-code server. The MCP tool set also includes `clear_cart`.

Run a real MCP-client check against the running app:

```powershell
python scripts/mcp_smoke.py
```

This uses the OpenAI Agents SDK’s Streamable HTTP MCP client to discover tools, search, add a seeded dish, preview, place, and track an order. It also checks that unauthenticated tool discovery is rejected. A local test token can be obtained with the request above. For MCP Inspector, connect its Streamable HTTP transport to `/mcp` and set the same bearer header.

## Tests and evaluation

Core tests use temporary SQLite databases and cover auth, diet mapping, allergen/budget/closed-restaurant guardrails, user isolation, location-based ETA, confirmation freshness/reuse/expiry, high-total approval, cancellation, and seed idempotence:

```powershell
python -m pytest -q
```

The end-to-end intent evaluator defaults to all 40 supplied intents and calls `/api/chat`, which invokes the live Genie MCP tools. Before running it:

1. Set `OPENAI_API_KEY` in `.env` and restart the app.
2. Set `TWIGGY_EVAL_LOCATIONS_JSON` to a JSON object with an `address`, `latitude`, and `longitude` for each of Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, and Pune. Coordinates must represent the explicitly chosen test delivery point for that city.
3. Optionally set `EVAL_INPUT_USD_PER_1M_TOKENS` and `EVAL_OUTPUT_USD_PER_1M_TOKENS`; without provider rates the report lists token totals but marks model cost unavailable. The evaluation assumes locally hosted tool calls have no per-call fee.

```powershell
python scripts/evaluate.py
```

Use `--limit 25` for the minimum-size run. The script evaluates observed cart contents and reply behavior against each supplied `expect` object and writes `EVALUATION.md`.

## Environment variables

See [.env.example](.env.example). Set `APP_ENV=production` before deployment; this disables `/api/eval/token`. Login, signup, and chat have per-IP request limits. The main variables are `DATABASE_URL`, `APP_BASE_URL`, `APP_ENV`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `TRAVEL_SPEED_KMH`, `SIMULATOR_STAGE_SECONDS`, `TOKEN_TTL_HOURS`, `CONFIRMATION_TTL_SECONDS`, and `MAX_ORDER_TOTAL_INR`.

## Deployment

The included Dockerfile builds the FastAPI app; Compose provides a local PostgreSQL and app setup. For a deployment, use a managed PostgreSQL service, set `DATABASE_URL`, `APP_BASE_URL` to the public HTTPS origin, `COOKIE_SECURE=true`, and provide `OPENAI_API_KEY` through the host’s secret store. Expose `/mcp` over HTTPS and ensure the configured MCP resource URL matches the public URL. No public deployment or production database is configured in this repository.

