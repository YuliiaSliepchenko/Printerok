# PrinterOk — notes for AI coding agents

Site name: **PrinterOk** (engine/internal name: 3D HUB AI OS). UI language: Ukrainian. Status and roadmap: `PROGRESS.md`. Setup and admin access: `README.md`.

## Stack (keep it)
- FastAPI + SQLite (`app/`), no ORM: `db.q / q1 / ex / tx / row(s)`; `row()` turns `*_json` columns into keys without the suffix (`images_json` → `images`).
- Schema: `SCHEMA` in `app/db.py` (`CREATE TABLE IF NOT EXISTS`) plus additive `MIGRATIONS` for new columns. Never drop or rename columns that hold data.
- Frontend: vanilla JS SPA, no build step (`web/app.js`, `web/admin.js`, `web/styles.css`). No new dependencies without a real need.
- Money is in integer kopiyky. Prices come only from the Pricing Engine (`pricing.py` / `pricing_service.py`). No LLM in pricing.

## Rules
- **One business logic for web and Telegram.** Admin writes go through service modules (`app/catalog.py`, `app/tools.py`, `app/requests_service.py`) with a `source` argument (`web`/`telegram`/`ai`/`cli`). API handlers stay thin.
- Admin API: `/api/v1/admin/*` is protected server-side by `require_admin`. Roles are granted only via the CLI (`python -m app.manage …`). No default passwords anywhere.
- Mutating API calls need the `X-Hub-Client: 1` header (CSRF guard in `main.py`).
- Public product responses go through `catalog.public_product()`, so consignment and other internal prices never leak.
- Stock changes only via `catalog.adjust_stock()` (a `stock_movements` row), never by a direct UPDATE. Filament likewise only via `materials.register_receipt()` / `materials.move_spool()`.
- Colours: a receipt adds a colour to the library, but only `model_colors` (the palette) makes it orderable. The one gate is `materials.resolve_order_color()`, called from `pricing_service.build_input` (every estimate, cart line and request; `strict_color=True` on request submit). Never add a second, UI-only check in place of it.
- Never invent spool weight, price or quantity: unknown stays NULL.
- PRINT DROP (`app/drops.py`): a drop order line carries `options.drop_item_id` + `color_id` and is gated by `drops.resolve_order()` (drop open, before deadline, colour in the drop item, not CONSIGNMENT). The plan is never stored as a number: STOCK/CONSIGNMENT/RESERVE live in `drop_item_colors`, and customer demand lives in `drop_orders` (UNIQUE per request item), kept in sync by `drops.sync_request()`. Every request status write must call it.
- Tests share one fake IP; `tests/conftest.py` resets the in-memory rate limiter per test. Don't raise the production limits to make tests pass.
- SQLite `LOWER()` doesn't fold Cyrillic, so compare names with Python `casefold()`. Format Decimals as plain strings (`materials._g`), never `str(d.normalize())` (that gives `7.5E+2`).
- Pydantic model class names in `api.py` must be unique: annotations resolve at `include_router` time, so a later class with the same name silently replaces an earlier one.
- Do not modify `product_photos/` (original photos). Admin uploads go to `storage/media/uploads/`.
- Don't fake: unbuilt modules stay marked «скоро» in the admin sidebar (`NAV` in `admin.js`). No invented stats, no buttons that do nothing.

## Frontend building blocks (reuse, don't duplicate)
- `ProductCard({...})` + `gridHTML()`: the one card and grid for every catalog-like list.
- `backNav({ fallback, label, crumbs })`: back button + breadcrumbs on every inner page. Return URLs pass `safeInternal()`.
- `go(url)` pushes `{from}` into `history.state`. View state (scroll, pages loaded, anchor card, `[data-persist]` fields) is restored on back.
- `guardPage(el, saveFn)` + `markSaved()`: unsaved-changes dialog for admin editors.
- Admin pages: `shell(html, { crumbs, fallback, label })` in `admin.js`. Register new sections in `NAV`.

## Verify before claiming done
- `python -m pytest -q` (must stay green).
- Check UI changes in a real browser at desktop and phone widths. Run the server on a **copy** of `storage/3dhub.sqlite3` (`HUB_DB_PATH`, `HUB_MEDIA_DIR`, `HUB_UPLOAD_DIR` env vars) so the owner's data stays untouched.
- Windows console is cp1251: CLI output must not crash on symbols (`manage.py` sets `errors="replace"`).
