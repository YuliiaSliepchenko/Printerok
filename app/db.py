"""SQLite storage. One schema for the whole 3D HUB AI OS: shop + model explorer + pricing + requests."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import config

SCHEMA = r"""
PRAGMA foreign_keys = ON;

-- ───────────── core shop ─────────────
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT UNIQUE,
  name TEXT,
  phone TEXT,
  telegram TEXT,
  password_hash TEXT,
  role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer','admin','supplier')),
  is_guest INTEGER NOT NULL DEFAULT 0,
  customer_type TEXT NOT NULL DEFAULT 'RETAIL',
  telegram_user_id INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
  slug TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  sku TEXT GENERATED ALWAYS AS (printf('PO-%06d', id)) VIRTUAL,
  deleted_at TEXT,
  title TEXT NOT NULL,
  description TEXT,
  category_slug TEXT REFERENCES categories(slug),
  price_kop INTEGER,                 -- NULL = price on request
  stock INTEGER NOT NULL DEFAULT 0,
  variants_json TEXT NOT NULL DEFAULT '[]',
  images_json TEXT NOT NULL DEFAULT '[]',
  is_active INTEGER NOT NULL DEFAULT 1,
  source_model_id INTEGER REFERENCES external_models(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_type TEXT NOT NULL,
  product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  UNIQUE (user_id, product_id, model_id)
);
CREATE TABLE IF NOT EXISTS carts (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cart_items (
  id INTEGER PRIMARY KEY,
  cart_id INTEGER NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
  item_type TEXT NOT NULL CHECK (item_type IN ('READY_PRODUCT','EXTERNAL_MODEL','CUSTOM_MODEL','CUSTOMER_UPLOADED_MODEL')),
  product_id INTEGER REFERENCES products(id),
  model_id INTEGER REFERENCES external_models(id),
  upload_ids_json TEXT NOT NULL DEFAULT '[]',
  title TEXT,
  qty INTEGER NOT NULL DEFAULT 1 CHECK (qty > 0),
  options_json TEXT NOT NULL DEFAULT '{}',
  comment TEXT,
  estimate_id INTEGER REFERENCES print_estimates(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY,
  channel TEXT NOT NULL,
  request_id INTEGER REFERENCES quote_requests(id),
  user_id INTEGER REFERENCES users(id),
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL,              -- SENT / FAILED / NOT_CONFIGURED / UNREAD / READ
  error TEXT,
  external_message_id TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER,
  source TEXT NOT NULL DEFAULT 'web',
  action TEXT NOT NULL,
  entity TEXT,
  entity_id TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

-- ───────────── model providers ─────────────
CREATE TABLE IF NOT EXISTS model_providers (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  base_url TEXT,
  browse_url TEXT,
  search_url_template TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  active_modes_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'UNKNOWN',
  status_checked_at TEXT,
  notes TEXT,
  sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS provider_capabilities (
  provider_id TEXT NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
  capability TEXT NOT NULL,
  supported INTEGER NOT NULL DEFAULT 0,
  verified INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  PRIMARY KEY (provider_id, capability)
);
CREATE TABLE IF NOT EXISTS category_mappings (
  id INTEGER PRIMARY KEY,
  provider_id TEXT NOT NULL REFERENCES model_providers(id),
  external_category TEXT NOT NULL,
  category_slug TEXT NOT NULL REFERENCES categories(slug),
  UNIQUE (provider_id, external_category)
);
CREATE TABLE IF NOT EXISTS external_models (
  id INTEGER PRIMARY KEY,
  item_type TEXT NOT NULL DEFAULT 'EXTERNAL_MODEL',
  provider_id TEXT NOT NULL REFERENCES model_providers(id),
  external_id TEXT NOT NULL,
  source_url TEXT,
  title TEXT NOT NULL,
  author TEXT,
  author_url TEXT,
  description TEXT,
  categories_json TEXT NOT NULL DEFAULT '[]',
  tags_json TEXT NOT NULL DEFAULT '[]',
  image_usage_permission TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (image_usage_permission IN ('ALLOWED','NOT_ALLOWED','UNKNOWN')),
  license_type TEXT,
  commercial_license_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  license_verified_at TEXT,
  file_formats_json TEXT NOT NULL DEFAULT '[]',
  estimated_weight_g TEXT,           -- Decimal as text, nullable
  estimated_print_time_seconds INTEGER,
  material TEXT,
  nozzle_size TEXT,
  layer_height TEXT,
  infill TEXT,
  dim_x_mm TEXT, dim_y_mm TEXT, dim_z_mm TEXT,
  metadata_source TEXT NOT NULL DEFAULT 'MANUAL_IMPORT',
  last_synced_at TEXT,
  is_published INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER REFERENCES users(id),
  likes_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (provider_id, external_id)
);
CREATE TABLE IF NOT EXISTS external_model_images (
  id INTEGER PRIMARY KEY,
  model_id INTEGER NOT NULL REFERENCES external_models(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  usage_permission TEXT NOT NULL DEFAULT 'UNKNOWN',
  sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS external_model_files (
  id INTEGER PRIMARY KEY,
  model_id INTEGER NOT NULL REFERENCES external_models(id) ON DELETE CASCADE,
  file_name TEXT NOT NULL,
  format TEXT,
  source_url TEXT,
  upload_id INTEGER REFERENCES customer_uploads(id),
  authorized_for_production INTEGER NOT NULL DEFAULT 0,
  size_bytes INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS external_model_licenses (
  id INTEGER PRIMARY KEY,
  model_id INTEGER NOT NULL REFERENCES external_models(id) ON DELETE CASCADE,
  license_type TEXT,
  status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (status IN ('VERIFIED_COMMERCIAL','COMMERCIAL_LICENSE_REQUIRED','PERSONAL_USE_ONLY','UNKNOWN','EXPIRED','RESTRICTED')),
  print_right TEXT NOT NULL DEFAULT 'UNKNOWN',       -- ALLOWED / NOT_ALLOWED / UNKNOWN
  sale_right TEXT NOT NULL DEFAULT 'UNKNOWN',
  image_right TEXT NOT NULL DEFAULT 'UNKNOWN',
  author TEXT,
  terms_url TEXT,
  proof TEXT,
  license_cost_kop INTEGER,
  verified_by INTEGER REFERENCES users(id),
  verified_at TEXT,
  expires_at TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS license_verifications (
  id INTEGER PRIMARY KEY,
  license_id INTEGER NOT NULL REFERENCES external_model_licenses(id),
  model_id INTEGER NOT NULL REFERENCES external_models(id),
  status TEXT NOT NULL,
  note TEXT,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_print_profiles (
  id INTEGER PRIMARY KEY,
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  upload_id INTEGER REFERENCES customer_uploads(id),
  name TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('PROVIDER_PROFILE','SLICED','MANUAL_ESTIMATE')),
  slicer TEXT,
  material TEXT,
  quality TEXT,
  nozzle_size TEXT,
  layer_height TEXT,
  infill TEXT,
  weight_g TEXT,                     -- model material per unit
  support_weight_g TEXT,
  print_time_seconds INTEGER,
  plates_per_unit INTEGER,
  units_per_plate INTEGER,
  colors_count INTEGER,
  slicing_job_id INTEGER REFERENCES slicing_jobs(id),
  is_default INTEGER NOT NULL DEFAULT 0,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_import_jobs (
  id INTEGER PRIMARY KEY,
  mode TEXT NOT NULL,
  provider_id TEXT,
  input_url TEXT,
  status TEXT NOT NULL,
  result_model_id INTEGER REFERENCES external_models(id),
  error TEXT,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_collections (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_collection_items (
  id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES model_collections(id) ON DELETE CASCADE,
  item_type TEXT NOT NULL,
  product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  qty INTEGER NOT NULL DEFAULT 1 CHECK (qty > 0),
  comment TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (collection_id, product_id, model_id)
);

-- ───────────── pricing ─────────────
CREATE TABLE IF NOT EXISTS material_rates (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL,                -- PLA, PETG ...; versions share code
  name TEXT NOT NULL,
  purchase_price_per_kg_kop INTEGER NOT NULL,
  rate_per_g_kop TEXT,               -- optional explicit tariff per gram (Decimal kop); else purchase/1000
  density_g_cm3 TEXT NOT NULL DEFAULT '1.24',
  color TEXT,
  manufacturer TEXT,
  complexity_coef TEXT NOT NULL DEFAULT '1',
  multicolor_coef TEXT NOT NULL DEFAULT '1',
  min_cost_kop INTEGER NOT NULL DEFAULT 0,
  extra_cost_kop INTEGER NOT NULL DEFAULT 0,
  available INTEGER NOT NULL DEFAULT 1,
  effective_from TEXT NOT NULL,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS printer_rates (
  id INTEGER PRIMARY KEY,
  printer_id TEXT NOT NULL,
  printer_model TEXT NOT NULL,
  technology TEXT NOT NULL DEFAULT 'FDM',
  rate_mode TEXT NOT NULL DEFAULT 'SINGLE_HOURLY' CHECK (rate_mode IN ('SINGLE_HOURLY','DETAILED')),
  hourly_rate_kop INTEGER,           -- SINGLE_HOURLY: all-in machine rate (energy+depreciation+maintenance)
  average_power_w INTEGER,
  electricity_rate_kop TEXT,         -- per kWh, DETAILED only
  depreciation_rate_kop INTEGER,     -- per hour, DETAILED only
  maintenance_rate_kop INTEGER,      -- per hour, DETAILED only
  operator_rate_kop INTEGER,         -- per labour hour (both modes; labour is never inside machine rate)
  supported_materials_json TEXT NOT NULL DEFAULT '[]',
  bed_x_mm INTEGER, bed_y_mm INTEGER, bed_z_mm INTEGER,
  is_default INTEGER NOT NULL DEFAULT 0,
  is_current INTEGER NOT NULL DEFAULT 1,
  effective_from TEXT NOT NULL,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pricing_rules (
  mode TEXT PRIMARY KEY,
  priority INTEGER NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  description TEXT
);
CREATE TABLE IF NOT EXISTS pricing_rule_versions (
  id INTEGER PRIMARY KEY,
  version INTEGER NOT NULL UNIQUE,
  settings_json TEXT NOT NULL,       -- full immutable snapshot of fees, strategy, priorities, quality profiles
  note TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS category_pricing_rules (
  id INTEGER PRIMARY KEY,
  category_slug TEXT NOT NULL REFERENCES categories(slug),
  rule_type TEXT NOT NULL CHECK (rule_type IN ('FIXED_UNIT','COEF')),
  unit_price_kop INTEGER,
  coef TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_price_overrides (
  id INTEGER PRIMARY KEY,
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
  retail_price_kop INTEGER,
  consignment_price_kop INTEGER,
  min_price_kop INTEGER,
  custom_coef TEXT,
  auto_locked INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wholesale_tiers (
  id INTEGER PRIMARY KEY,
  scope TEXT NOT NULL CHECK (scope IN ('GLOBAL','MODEL','PRODUCT')),
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
  min_qty INTEGER NOT NULL CHECK (min_qty > 0),
  discount_pct TEXT,                 -- GLOBAL: percentage discount
  unit_price_kop INTEGER,            -- MODEL/PRODUCT: explicit wholesale unit price
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_prices (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  model_id INTEGER REFERENCES external_models(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
  unit_price_kop INTEGER NOT NULL,
  is_current INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS print_estimates (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id),
  item_type TEXT NOT NULL,
  model_id INTEGER REFERENCES external_models(id),
  product_id INTEGER REFERENCES products(id),
  upload_ids_json TEXT NOT NULL DEFAULT '[]',
  qty INTEGER NOT NULL,
  options_json TEXT NOT NULL,
  params_hash TEXT NOT NULL,
  mode TEXT NOT NULL,
  accuracy TEXT NOT NULL,
  unit_price_kop INTEGER,
  total_price_kop INTEGER,
  cost_kop INTEGER,
  pricing_version_id INTEGER REFERENCES pricing_rule_versions(id),
  material_rate_id INTEGER REFERENCES material_rates(id),
  printer_rate_id INTEGER REFERENCES printer_rates(id),
  profile_id INTEGER REFERENCES model_print_profiles(id),
  warnings_json TEXT NOT NULL DEFAULT '[]',
  snapshot_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS estimate_items (
  id INTEGER PRIMARY KEY,
  estimate_id INTEGER NOT NULL REFERENCES print_estimates(id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  label TEXT NOT NULL,
  amount_kop INTEGER NOT NULL,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS slicing_jobs (
  id INTEGER PRIMARY KEY,
  model_id INTEGER REFERENCES external_models(id),
  upload_id INTEGER REFERENCES customer_uploads(id),
  request_item_id INTEGER REFERENCES quote_request_items(id),
  slicer TEXT NOT NULL,
  printer_rate_id INTEGER REFERENCES printer_rates(id),
  material TEXT,
  options_json TEXT NOT NULL DEFAULT '{}',
  qty INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL CHECK (status IN ('QUEUED','RUNNING','DONE','FAILED','MANUAL_ENTRY','UNAVAILABLE')),
  weight_g TEXT, support_weight_g TEXT, print_time_seconds INTEGER, plates INTEGER,
  result_json TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS customer_uploads (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  original_name TEXT NOT NULL,
  stored_name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,                -- MODEL / IMAGE / DOCUMENT
  format TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  rights_declared INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

-- ───────────── requests (single unified request flow) ─────────────
CREATE TABLE IF NOT EXISTS quote_requests (
  id INTEGER PRIMARY KEY,
  number TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL REFERENCES users(id),
  contact_name TEXT, contact_phone TEXT, contact_email TEXT, contact_telegram TEXT,
  customer_type TEXT NOT NULL DEFAULT 'RETAIL',
  cooperation_type TEXT NOT NULL DEFAULT 'RETAIL',   -- RETAIL / WHOLESALE / CONSIGNMENT / PARTNER
  purpose TEXT NOT NULL DEFAULT 'PERSONAL',          -- PERSONAL / RESALE
  desired_date TEXT,
  comment TEXT,
  status TEXT NOT NULL DEFAULT 'NEW',
  assigned_supplier_id INTEGER REFERENCES users(id),
  known_total_kop INTEGER NOT NULL DEFAULT 0,
  unpriced_count INTEGER NOT NULL DEFAULT 0,
  min_order_kop INTEGER NOT NULL DEFAULT 0,
  snapshot_json TEXT NOT NULL DEFAULT '{}',
  accepted_quote_version_id INTEGER,
  telegram_message_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_request_items (
  id INTEGER PRIMARY KEY,
  request_id INTEGER NOT NULL REFERENCES quote_requests(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  item_type TEXT NOT NULL,
  product_id INTEGER REFERENCES products(id),
  model_id INTEGER REFERENCES external_models(id),
  upload_ids_json TEXT NOT NULL DEFAULT '[]',
  title TEXT NOT NULL,
  image_url TEXT,
  provider_id TEXT,
  source_url TEXT,
  qty INTEGER NOT NULL CHECK (qty > 0),
  options_json TEXT NOT NULL DEFAULT '{}',
  comment TEXT,
  license_status TEXT,
  preliminary_unit_kop INTEGER,
  preliminary_total_kop INTEGER,
  confirmed_unit_kop INTEGER,
  confirmed_total_kop INTEGER,
  accuracy TEXT NOT NULL DEFAULT 'UNKNOWN',          -- current (changes on confirmation / acceptance)
  preliminary_accuracy TEXT NOT NULL DEFAULT 'UNKNOWN',  -- frozen accuracy of the preliminary estimate
  pricing_mode TEXT,
  pricing_version_id INTEGER REFERENCES pricing_rule_versions(id),
  estimate_id INTEGER REFERENCES print_estimates(id),
  supplier_cost_kop INTEGER,
  rights_verified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS request_status_history (
  id INTEGER PRIMARY KEY,
  request_id INTEGER NOT NULL REFERENCES quote_requests(id) ON DELETE CASCADE,
  from_status TEXT, to_status TEXT NOT NULL,
  actor_user_id INTEGER, actor_label TEXT, source TEXT NOT NULL, note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supplier_quotes (
  id INTEGER PRIMARY KEY,
  request_id INTEGER NOT NULL REFERENCES quote_requests(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES quote_request_items(id) ON DELETE CASCADE,
  supplier_id INTEGER REFERENCES users(id),
  source TEXT NOT NULL DEFAULT 'web',
  unit_cost_kop INTEGER,
  material_g TEXT,
  print_time_seconds INTEGER,
  lead_days INTEGER,
  comment TEXT,
  production_status TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_versions (
  id INTEGER PRIMARY KEY,
  request_id INTEGER NOT NULL REFERENCES quote_requests(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  items_json TEXT NOT NULL,          -- frozen per-item confirmed prices
  total_kop INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('OFFERED','ACCEPTED','SUPERSEDED')),
  created_by INTEGER, created_at TEXT NOT NULL, accepted_at TEXT,
  UNIQUE (request_id, version)
);

CREATE INDEX IF NOT EXISTS ix_models_provider ON external_models(provider_id);
CREATE INDEX IF NOT EXISTS ix_req_user ON quote_requests(user_id);
CREATE INDEX IF NOT EXISTS ix_req_items ON quote_request_items(request_id);
CREATE INDEX IF NOT EXISTS ix_fav_user ON favorites(user_id);

-- ───────────── warehouse: every stock change is a movement (no silent overwrites) ─────────────
CREATE TABLE IF NOT EXISTS stock_movements (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  delta INTEGER NOT NULL,
  balance_after INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('RECEIPT','SALE','RETURN','WRITE_OFF','ADJUSTMENT','INVENTORY')),
  note TEXT,
  user_id INTEGER REFERENCES users(id),
  source TEXT NOT NULL DEFAULT 'web',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_stock_mov_product ON stock_movements(product_id);

-- ───────────── materials & central colour library (TASK 7) ─────────────
-- A colour is a concrete filament (material type + manufacturer + name). It is created by the owner or automatically
-- by a material receipt. Being in the library does NOT make a colour orderable for any model: see model_colors.
CREATE TABLE IF NOT EXISTS colors (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  material_code TEXT NOT NULL,              -- material_rates.code (PLA, PETG, …)
  manufacturer TEXT,
  sku TEXT,
  hex TEXT,                                 -- #RRGGBB swatch
  gradient_json TEXT NOT NULL DEFAULT '[]', -- extra stops for gradient / dual / rainbow filaments
  effect TEXT NOT NULL DEFAULT 'NONE',
  surcharge_kop INTEGER NOT NULL DEFAULT 0, -- default extra price per unit for this colour
  price_coef TEXT NOT NULL DEFAULT '1',     -- multiplies the material cost in automatic estimates
  is_active INTEGER NOT NULL DEFAULT 1,
  allow_without_stock INTEGER NOT NULL DEFAULT 0,
  photo_url TEXT,
  note TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS material_receipts (
  id INTEGER PRIMARY KEY,
  supplier TEXT,
  document TEXT,
  note TEXT,
  user_id INTEGER REFERENCES users(id),
  source TEXT NOT NULL DEFAULT 'web',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spools (
  id INTEGER PRIMARY KEY,
  color_id INTEGER NOT NULL REFERENCES colors(id),
  receipt_id INTEGER REFERENCES material_receipts(id),
  net_weight_g TEXT,                        -- NULL = unknown (never invented)
  remaining_g TEXT,                         -- NULL = unknown
  purchase_price_kop INTEGER,               -- NULL = unknown
  photo_url TEXT,
  label_text TEXT,
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','EMPTY','WRITTEN_OFF')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS material_movements (
  id INTEGER PRIMARY KEY,
  spool_id INTEGER REFERENCES spools(id),
  color_id INTEGER NOT NULL REFERENCES colors(id),
  delta_g TEXT,                             -- NULL when the weight is unknown
  reason TEXT NOT NULL CHECK (reason IN ('RECEIPT','CONSUMPTION','WRITE_OFF','INVENTORY','EMPTY')),
  note TEXT,
  user_id INTEGER REFERENCES users(id),
  source TEXT NOT NULL DEFAULT 'web',
  created_at TEXT NOT NULL
);
-- Palette of a model: which library colours a customer may order for this model, and on which terms.
CREATE TABLE IF NOT EXISTS model_colors (
  id INTEGER PRIMARY KEY,
  model_id INTEGER NOT NULL REFERENCES external_models(id) ON DELETE CASCADE,
  color_id INTEGER NOT NULL REFERENCES colors(id),
  surcharge_kop INTEGER,                    -- NULL = use the colour's default surcharge
  modes_json TEXT NOT NULL DEFAULT '["RETAIL","WHOLESALE","CONSIGNMENT","PARTNER"]',
  is_active INTEGER NOT NULL DEFAULT 1,
  sort INTEGER NOT NULL DEFAULT 0,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (model_id, color_id)
);
-- ───────────── PRINT DROP / «Актуальне» (TASK 6) ─────────────
-- A drop is a production batch published by the owner. Customers join it by ordering allowed colours of its models.
CREATE TABLE IF NOT EXISTS drops (
  id INTEGER PRIMARY KEY,
  number INTEGER NOT NULL UNIQUE,           -- shown as «Партія №008»
  title TEXT NOT NULL,
  description TEXT,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','CLOSED','IN_PRODUCTION','DONE','CANCELLED')),
  order_deadline TEXT,                      -- YYYY-MM-DD, last day to join
  production_date TEXT,
  ready_date TEXT,
  cover_url TEXT,
  copied_from_id INTEGER REFERENCES drops(id),
  created_by INTEGER REFERENCES users(id),
  published_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drop_items (
  id INTEGER PRIMARY KEY,
  drop_id INTEGER NOT NULL REFERENCES drops(id) ON DELETE CASCADE,
  model_id INTEGER NOT NULL REFERENCES external_models(id),
  price_retail_kop INTEGER,                 -- NULL = Pricing Engine decides
  price_wholesale_kop INTEGER,
  wholesale_min_qty INTEGER,
  is_active INTEGER NOT NULL DEFAULT 1,
  sort INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (drop_id, model_id)
);
-- Owner's own quantities per colour. Customer quantities are NOT stored here: they come from drop_orders.
CREATE TABLE IF NOT EXISTS drop_item_colors (
  id INTEGER PRIMARY KEY,
  drop_item_id INTEGER NOT NULL REFERENCES drop_items(id) ON DELETE CASCADE,
  color_id INTEGER NOT NULL REFERENCES colors(id),
  stock_qty INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),             -- STOCK_QTY: for own warehouse
  consignment_qty INTEGER NOT NULL DEFAULT 0 CHECK (consignment_qty >= 0), -- CONSIGNMENT_QTY: owner distributes to shops
  reserve_qty INTEGER NOT NULL DEFAULT 0 CHECK (reserve_qty >= 0),         -- RESERVE_QTY: spare / defects
  surcharge_kop INTEGER,                    -- NULL = colour default
  is_active INTEGER NOT NULL DEFAULT 1,
  sort INTEGER NOT NULL DEFAULT 0,
  UNIQUE (drop_item_id, color_id)
);
-- Confirmed customer demand. One row per request item (UNIQUE) → re-confirming never duplicates.
CREATE TABLE IF NOT EXISTS drop_orders (
  id INTEGER PRIMARY KEY,
  drop_item_color_id INTEGER NOT NULL REFERENCES drop_item_colors(id),
  request_id INTEGER NOT NULL REFERENCES quote_requests(id) ON DELETE CASCADE,
  request_item_id INTEGER NOT NULL UNIQUE REFERENCES quote_request_items(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK (channel IN ('RETAIL','WHOLESALE')),
  qty INTEGER NOT NULL CHECK (qty > 0),
  status TEXT NOT NULL CHECK (status IN ('PENDING','CONFIRMED','CANCELLED')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_drop_items_drop ON drop_items(drop_id);
CREATE INDEX IF NOT EXISTS ix_drop_orders_dic ON drop_orders(drop_item_color_id);
CREATE INDEX IF NOT EXISTS ix_spools_color ON spools(color_id);
CREATE INDEX IF NOT EXISTS ix_model_colors_model ON model_colors(model_id);

CREATE TABLE IF NOT EXISTS partner_shops (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS partner_shop_members (
  shop_id INTEGER NOT NULL REFERENCES partner_shops(id),
  telegram_user_id INTEGER NOT NULL,
  PRIMARY KEY (shop_id, telegram_user_id)
);
CREATE TABLE IF NOT EXISTS partner_shop_stock (
  id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES partner_shops(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  variant TEXT NOT NULL DEFAULT '',
  variant_key TEXT NOT NULL DEFAULT '',
  quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
  UNIQUE(shop_id, product_id, variant_key)
);
CREATE TABLE IF NOT EXISTS partner_shop_movements (
  id INTEGER PRIMARY KEY,
  stock_id INTEGER NOT NULL REFERENCES partner_shop_stock(id),
  delta INTEGER NOT NULL,
  balance INTEGER NOT NULL,
  user_id INTEGER REFERENCES users(id),
  telegram_user_id INTEGER,
  telegram_message_id INTEGER,
  created_at TEXT NOT NULL,
  UNIQUE (telegram_user_id, telegram_message_id)
);
CREATE TABLE IF NOT EXISTS partner_shop_chat (
  telegram_user_id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES partner_shops(id),
  mode TEXT NOT NULL CHECK (mode IN ('in','out')),
  pending_json TEXT,
  updated_at TEXT NOT NULL
);

-- ───────────── Telegram AI Admin (TASK 8) ─────────────
-- Every write the assistant proposes is stored here first and runs only after the owner presses «Підтвердити».
CREATE TABLE IF NOT EXISTS ai_actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER, tg_user_id INTEGER, user_id INTEGER REFERENCES users(id),
  tool TEXT NOT NULL, args_json TEXT NOT NULL, summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','RUNNING','DONE','FAILED','CANCELLED','EXPIRED')),
  result TEXT, error TEXT, source TEXT NOT NULL DEFAULT 'telegram',
  created_at TEXT NOT NULL, decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_ai_actions_status ON ai_actions(status, id);
-- Short text history per chat (context for «цієї моделі»). Text only, no tool payloads.
CREATE TABLE IF NOT EXISTS ai_chat (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, role TEXT NOT NULL CHECK (role IN ('user','assistant')),
  text TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_chat ON ai_chat(chat_id, id);
-- Photos received from the owner (saved to media/uploads), waiting for the instruction that uses them.
CREATE TABLE IF NOT EXISTS tg_media (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, media_group_id TEXT, url TEXT NOT NULL,
  used INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
-- Telegram re-delivers an update when the webhook is slow: process each update_id once.
CREATE TABLE IF NOT EXISTS tg_updates (update_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL);
"""

_local = threading.local()


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = connect()
        _local.conn = conn
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = get_conn()
    if conn.in_transaction:  # nested: join outer transaction
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def q(sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    return get_conn().execute(sql, params).fetchall()


def q1(sql: str, params: tuple | list = ()) -> sqlite3.Row | None:
    return get_conn().execute(sql, params).fetchone()


def ex(sql: str, params: tuple | list = ()) -> int:
    cur = get_conn().execute(sql, params)
    return cur.lastrowid


def row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    for k in list(d):
        if k.endswith("_json") and isinstance(d[k], str):
            try:
                d[k[:-5]] = json.loads(d[k])
            except ValueError:
                d[k[:-5]] = None
            del d[k]
    return d


def rows(rs) -> list[dict[str, Any]]:
    return [row(r) for r in rs]


def json_list(s: str | None) -> list:
    try:
        v = json.loads(s or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def audit(user_id: int | None, action: str, entity: str | None = None, entity_id=None,
          details: dict | None = None, source: str = "web") -> None:
    ex("INSERT INTO audit_log(user_id, source, action, entity, entity_id, details_json, created_at) VALUES (?,?,?,?,?,?,?)",
       (user_id, source, action, entity, None if entity_id is None else str(entity_id), j(details or {}), now()))


# Additive migrations for databases created by earlier versions: (table, column, column DDL)
MIGRATIONS = [
    ("products", "deleted_at", "TEXT"),
    ("products", "sku", "TEXT GENERATED ALWAYS AS (printf('PO-%06d', id)) VIRTUAL"),
    ("quote_request_items", "rights_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("quote_request_items", "preliminary_accuracy", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
]


def init_db() -> None:
    conn = get_conn()
    conn.executescript(SCHEMA)
    for table, column, ddl in MIGRATIONS:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_xinfo({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
