# Architecture

## Components

```text
Browser UI ──REST/cookie──┐
                          ├── FastAPI ── SQLAlchemy ── PostgreSQL
Genie agent ──MCP client──┤        ├── REST commerce API
External MCP client ──────┘        └── Streamable HTTP MCP at /mcp
```

All paths call the same service functions in `app/services.py`. The web Genie connects back to the local `/mcp` endpoint with the authenticated user’s bearer token. Genie’s tool filter removes `place_order` during model runs; after the user confirms a preview, the chat handler calls the same MCP tool itself.

## Authentication boundary

- Signup/login create random bearer tokens. The raw token is returned once and held in an HttpOnly, SameSite=Strict cookie for the web UI.
- PostgreSQL stores only SHA-256 token hashes, user ownership, expiry, and revocation time. Passwords are Argon2 hashes.
- REST dependencies and the MCP SDK’s `TokenVerifier` resolve the caller from the token. User IDs supplied by an LLM or client are not accepted for cart or order operations.
- The MCP SDK rejects missing, invalid, expired, or revoked bearer tokens before a tool runs. Tokens are issued by this app’s signup/login and evaluation-token routes; OAuth authorization-code discovery is not implemented.
- Access logs contain method, path, status, and duration only. They omit headers, query strings, request bodies, passwords, and tokens. Validation responses omit submitted values.

## Data and diet policy

The seed importer reads the original JSON files and uses stable dataset IDs as primary keys. It merges rows by ID, so repeated seeding updates source fields without duplicating records. The supplied JSON/CSV files are not rewritten.

Diet eligibility is deterministic:

- `veg`: only `veg_type=veg`.
- `jain`: `veg_type=veg` and `jain_friendly=true`.
- `eggetarian`: `veg_type=veg` or `egg`.
- `nonveg`: `veg`, `egg`, or `nonveg`.

An explicit narrower diet in a Genie turn is stored as a cart constraint and combined with the profile using the stricter mapping. Allergens are normalized and unioned with profile restrictions. The cart stores extra allergens, a narrower diet, and an optional request budget so later tool calls cannot silently drop them.

## Commerce flow

1. Search and menu operations use the authenticated profile and request filters.
2. `add_to_cart` requires an open restaurant in the profile city, an eligible dish, and a total within the lower of profile and request budget.
3. `preview_order` rechecks the cart and computes distance/ETA. It stores a confirmation hash bound to user, cart ID/version, profile constraints/location, restaurant status, dish IDs, quantities, and current prices.
4. `place_order` accepts the raw confirmation ID, hashes it for lookup, and locks the row in a transaction. It rejects another user’s ID, expired/used IDs, changed cart/profile/price/open state, invalid constraints, missing delivery location, or missing explicit approval. The ID is consumed in the same transaction that writes the order and order lines.
5. Totals above the configured ₹2,000 limit require a second affirmative string in addition to the regular confirmation.
6. Tracking advances simulator stages when the configured interval has elapsed. Cancellation is allowed only before preparation begins.

## ETA

Users provide a delivery address plus exact coordinates, either manually or with the browser’s location permission. There is no implicit location lookup or city-center substitution. Travel time is `ceil(Haversine distance / configured average speed × 60)`. Total ETA is the maximum dish prep time plus that travel time. Road route and traffic data are not available in this demo.

The sample intents omit delivery locations. End-to-end eval therefore requires explicit evaluation coordinates configured outside the dataset. The evaluator does not generate or infer coordinates.

## Genie behavior

The conversation is persisted per user. On each user turn, deterministic extraction stores explicit allergen, narrower-diet, and budget constraints on that user’s cart before the model sees the request. The agent receives prior user/assistant text and profile preferences, and calls tools through Streamable HTTP with the user token.

The agent may search, edit, and preview, but its MCP client view blocks `place_order`. A generated preview is tracked in the user-owned conversation. A normal total needs one later affirmative; a total above ₹2,000 needs two separate affirmative chat turns. A non-affirmative edit clears pending chat approval, while server-side cart versions independently make prior previews stale.

For external MCP clients, `place_order` requires both a valid preview ID and an affirmative `user_confirmation` input. The MCP server can validate the field and the preview, but a separate MCP client controls how it obtains the person’s affirmative response.

## Prompt injection handling

Restaurant and dish text is untrusted. It is returned as catalog data, never executed as code or used to change authorization, diet, allergy, budget, address, confirmation state, or tool permissions. The UI inserts text with `textContent`; Genie instructions explicitly identify retrieved records as data. Safety decisions are repeated in deterministic service code during add, preview, and placement.

## Evaluation

`scripts/evaluate.py` reads the original `intents.json`, creates fresh eval users, sends each request through `/api/chat`, and checks observed replies/carts against each intent’s `expect` fields. The default is all 40 intents. It records task success, violations, average MCP calls, latency, token usage, and cost only when input/output token prices are configured. The supplied intent profiles lack location data; the evaluator requires explicit city test points. An evaluation result is not considered complete until run with an OpenAI key and those locations.

