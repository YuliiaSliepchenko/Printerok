"""3D HUB Pricing Engine — pure, deterministic, Decimal/kopiyky only. No LLM, no floats, no DB access.

Resolution: modes are tried in the configured priority order; the first *applicable* mode wins.
  CUSTOMER_SPECIFIC_PRICE  explicit price for this customer + item
  CONSIGNMENT_PRICE        cooperation_type == CONSIGNMENT and override has consignment price
  WHOLESALE_PRICE          explicit per-item wholesale tier unit price for qty
  FIXED_PRICE              owner-set retail price (override or ready product), base configuration only
  CATEGORY_RATE            category FIXED_UNIT tariff  (category COEF rules are a multiplier inside AUTOMATIC_ESTIMATE)
  AUTOMATIC_ESTIMATE       cost model from known weight/time (print profile / slicing)
  MANUAL_QUOTE             always applicable fallback: no price is invented, request goes to manual pricing

Cost  = Material + Machine + Energy + Labor + Preparation + PostProcessing + Packaging + License + WasteAllowance + Other
Price = Cost × (1 + markup)        when strategy == MARKUP
Price = Cost / (1 − margin)        when strategy == MARGIN      (never both)
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .money import D0, D1, dec, kop, kop_ceil, round_up_to

MODES = ["CUSTOMER_SPECIFIC_PRICE", "CONSIGNMENT_PRICE", "WHOLESALE_PRICE", "FIXED_PRICE",
         "CATEGORY_RATE", "AUTOMATIC_ESTIMATE", "MANUAL_QUOTE"]

ACCURACY = ["UNKNOWN", "ROUGH_ESTIMATE", "PROFILE_ESTIMATE", "SLICED_ESTIMATE", "MANUALLY_CONFIRMED", "ACCEPTED_QUOTE"]

ITEM_TYPES = ["READY_PRODUCT", "EXTERNAL_MODEL", "CUSTOM_MODEL", "CUSTOMER_UPLOADED_MODEL"]

DEFAULT_SETTINGS: dict[str, Any] = {
    "strategy": "MARKUP",              # MARKUP | MARGIN
    "markup_rate": "0.80",             # used only with MARKUP
    "margin_rate": "0.45",             # used only with MARGIN, must be < 1
    "mode_priority": list(MODES),
    "disabled_modes": [],
    "fees_kop": {
        "file_preparation": 3000,      # one-time per order line
        "slicing": 2000,               # one-time per line when no sliced profile exists
        "design_hourly": 60000,        # CUSTOM_MODEL design work (manual quote reference)
        "labor_hourly": 15000,         # fallback when printer has no operator rate
        "support_removal_per_unit": 500,
        "post_basic_per_unit": 1000,
        "painting_per_unit": 8000,
        "assembly_per_unit": 1500,
        "packaging_standard_per_unit": 500,
        "packaging_gift_per_unit": 3000,
        "personalization_per_unit": 5000,
        "commercial_license_per_line": 0,
    },
    "plate_setup_minutes": "10",
    "unit_handling_minutes": "2",
    "multicolor_purge_g_per_extra_color": "4",
    "defect_reserve_pct": "0.05",
    "batch_time_factor": "0.95",       # time saving when several units share a plate
    "plate_gap_mm": "5",
    "min_order_kop": 30000,
    "min_unit_kop": 3000,
    "round_unit_to_kop": 100,          # round unit price up to whole hryvnia
    "quality_profiles": {
        "ECONOMY": {"label": "Economy", "layer_height": "0.28", "infill_pct": "10", "time_coef": "0.75", "material_coef": "0.92"},
        "STANDARD": {"label": "Standard", "layer_height": "0.20", "infill_pct": "15", "time_coef": "1", "material_coef": "1"},
        "PREMIUM": {"label": "Premium", "layer_height": "0.12", "infill_pct": "15", "time_coef": "1.6", "material_coef": "1.03"},
        "ENGINEERING": {"label": "Engineering", "layer_height": "0.20", "infill_pct": "40", "time_coef": "1.35", "material_coef": "1.35"},
    },
    "strength_profiles": {
        "NORMAL": {"label": "Звичайна", "time_coef": "1", "material_coef": "1"},
        "REINFORCED": {"label": "Посилена", "time_coef": "1.15", "material_coef": "1.2"},
    },
}

OPTION_ENUMS = {
    "quality": ["ECONOMY", "STANDARD", "PREMIUM", "ENGINEERING"],
    "strength": ["NORMAL", "REINFORCED"],
    "post_processing": ["NONE", "BASIC", "PAINT"],
    "packaging": ["NONE", "STANDARD", "GIFT"],
}

# Options that change cost/time → changing them invalidates an estimate. Free-text fields don't.
PRICE_AFFECTING = ["material", "quality", "strength", "scale", "colors_count", "post_processing",
                   "assembly", "packaging", "personalization", "color_id", "drop_item_id"]


class PricingError(ValueError):
    pass


def validate_settings(s: dict) -> dict:
    """Validate a full settings snapshot; returns normalized copy. Raises PricingError."""
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    for k, v in s.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    if out["strategy"] not in ("MARKUP", "MARGIN"):
        raise PricingError("strategy must be MARKUP or MARGIN")
    markup, margin = dec(out["markup_rate"]), dec(out["margin_rate"])
    if markup < 0 or markup > 20:
        raise PricingError("markup_rate must be between 0 and 20")
    if not (D0 <= margin < D1):
        raise PricingError("margin_rate must be in [0, 1)")
    prio = out["mode_priority"]
    if sorted(prio) != sorted(MODES):
        raise PricingError("mode_priority must contain every mode exactly once")
    if prio[-1] != "MANUAL_QUOTE":
        raise PricingError("MANUAL_QUOTE must stay the final fallback")
    if "MANUAL_QUOTE" in out["disabled_modes"]:
        raise PricingError("MANUAL_QUOTE cannot be disabled")
    for name, v in out["fees_kop"].items():
        if not isinstance(v, int) or v < 0:
            raise PricingError(f"fee {name} must be a non-negative integer (kop)")
    for key in ("min_order_kop", "min_unit_kop", "round_unit_to_kop"):
        if not isinstance(out[key], int) or out[key] < 0:
            raise PricingError(f"{key} must be a non-negative integer (kop)")
    for key in ("plate_setup_minutes", "unit_handling_minutes", "multicolor_purge_g_per_extra_color",
                "defect_reserve_pct", "batch_time_factor", "plate_gap_mm"):
        if dec(out[key]) < 0:
            raise PricingError(f"{key} must be >= 0")
    if not (D0 < dec(out["batch_time_factor"]) <= D1):
        raise PricingError("batch_time_factor must be in (0, 1]")
    for group in ("quality_profiles", "strength_profiles"):
        for code, p in out[group].items():
            if dec(p["time_coef"]) <= 0 or dec(p["material_coef"]) <= 0:
                raise PricingError(f"{group}.{code}: coefficients must be > 0")
    return out


def normalize_options(raw: dict | None, defaults: dict | None = None) -> dict:
    raw = dict(raw or {})
    d = defaults or {}
    o: dict[str, Any] = {}
    o["material"] = str(raw.get("material") or d.get("material") or "PLA").upper()[:20]
    for key, allowed in OPTION_ENUMS.items():
        default = {"quality": d.get("quality") or "STANDARD", "strength": "NORMAL",
                   "post_processing": "NONE", "packaging": "STANDARD"}[key]
        v = str(raw.get(key) or default).upper()
        if v not in allowed:
            raise PricingError(f"{key}: unsupported value {v}")
        o[key] = v
    scale = dec(raw.get("scale"), D1)
    if not (Decimal("0.2") <= scale <= Decimal("5")):
        raise PricingError("scale must be between 0.2 and 5")
    o["scale"] = str(scale.normalize())
    colors = int(raw.get("colors_count") or d.get("colors_count") or 1)
    if not 1 <= colors <= 16:
        raise PricingError("colors_count must be 1..16")
    o["colors_count"] = colors
    for key in ("color_id", "drop_item_id"):
        v = raw.get(key)
        if v in (None, ""):
            o[key] = None
        else:
            try:
                o[key] = int(v)
            except (TypeError, ValueError) as exc:
                raise PricingError(f"{key}: некоректне значення") from exc
    o["assembly"] = bool(raw.get("assembly"))
    o["personalization"] = bool(raw.get("personalization"))
    # free text (does not affect price hash)
    for key, ln in (("color", 80), ("personalization_text", 200), ("size_note", 120), ("desired_date", 20), ("detail_note", 200)):
        v = raw.get(key)
        o[key] = str(v)[:ln] if v not in (None, "") else None
    return o


def params_hash(item_type: str, ref: str, qty: int, options: dict, extra: dict | None = None) -> str:
    key = {"t": item_type, "r": ref, "q": qty, "o": {k: options.get(k) for k in PRICE_AFFECTING}, "x": extra or {}}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]


@dataclass
class PricingInput:
    settings: dict
    item_type: str
    qty: int
    options: dict
    purpose: str = "PERSONAL"                 # PERSONAL | RESALE
    cooperation_type: str = "RETAIL"
    product: dict | None = None               # READY_PRODUCT row
    model: dict | None = None                 # external_models row
    profile: dict | None = None               # model_print_profiles row
    material: dict | None = None              # material_rates row (current)
    profile_material: dict | None = None      # material_rates row of the profile's material (density)
    printer: dict | None = None               # printer_rates row (current default)
    override: dict | None = None              # model_price_overrides row
    item_wholesale: list[dict] = field(default_factory=list)
    global_wholesale: list[dict] = field(default_factory=list)
    category_rule: dict | None = None
    category_coef_rule: dict | None = None
    customer_price: dict | None = None
    license: dict | None = None
    color: dict | None = None                 # resolved palette colour: {id, name, surcharge_kop, price_coef}


@dataclass
class PricingResult:
    mode: str
    accuracy: str
    unit_price_kop: int | None
    total_price_kop: int | None
    cost_kop: int | None = None
    lines: list[dict] = field(default_factory=list)      # breakdown: code/label/amount_kop/detail
    warnings: list[str] = field(default_factory=list)
    needs_manual: bool = False
    manual_reasons: list[str] = field(default_factory=list)
    production: dict = field(default_factory=dict)       # grams, hours, plates...
    skipped_modes: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _add(lines: list, code: str, label: str, amount: Decimal, detail: str = "") -> Decimal:
    lines.append({"code": code, "label": label, "amount_kop": kop(amount), "detail": detail})
    return amount


def _is_base_config(inp: PricingInput) -> tuple[bool, str]:
    o = inp.options
    if dec(o["scale"]) != D1:
        return False, "змінено масштаб"
    if o["strength"] != "NORMAL":
        return False, "змінено міцність"
    prof = inp.profile or {}
    base_q = (prof.get("quality") or "STANDARD").upper()
    if o["quality"] != base_q:
        return False, "змінено якість"
    base_mat = (prof.get("material") or (inp.model or {}).get("material") or "").upper()
    if base_mat and o["material"] != base_mat:
        return False, "змінено матеріал"
    base_colors = int(prof.get("colors_count") or 0) or None
    if base_colors and o["colors_count"] > base_colors:
        return False, "збільшено кількість кольорів"
    return True, ""


def _extras_per_unit(inp: PricingInput, lines: list) -> Decimal:
    """Customer-chosen add-ons charged on top of fixed/category prices (no markup applied)."""
    fees = inp.settings["fees_kop"]
    o = inp.options
    total = D0
    if o["packaging"] == "GIFT":
        total += _add(lines, "extra_packaging", "Подарункове пакування (за од.)", dec(fees["packaging_gift_per_unit"]))
    if o["personalization"]:
        total += _add(lines, "extra_personalization", "Персоналізація (за од.)", dec(fees["personalization_per_unit"]))
    if o["post_processing"] == "PAINT":
        total += _add(lines, "extra_painting", "Фарбування (за од.)", dec(fees["painting_per_unit"]))
    if o["assembly"]:
        total += _add(lines, "extra_assembly", "Складання (за од.)", dec(fees["assembly_per_unit"]))
    total += _color_surcharge(inp, lines)
    return total


def _color_surcharge(inp: PricingInput, lines: list) -> Decimal:
    c = inp.color or {}
    if int(c.get("surcharge_kop") or 0) > 0:
        return _add(lines, "color_surcharge", f"Доплата за колір «{c['name']}» (за од.)", dec(c["surcharge_kop"]))
    return D0


def _finalize_fixed(inp: PricingInput, mode: str, base_unit_kop: int, accuracy: str, label: str,
                    apply_global_wholesale: bool) -> PricingResult:
    lines: list[dict] = []
    _add(lines, "base_unit", label, dec(base_unit_kop))
    unit = dec(base_unit_kop) + _extras_per_unit(inp, lines)
    undiscounted_kop = kop_ceil(unit)
    warnings: list[str] = []
    if apply_global_wholesale:
        unit = _apply_global_wholesale(inp, unit, lines)
    unit_kop = round_up_to(kop_ceil(unit), int(inp.settings["round_unit_to_kop"]))
    # Discounts may not push below the configured floor; an explicit owner price itself is respected
    # (prices below the floor are only accepted on save with explicit confirmation).
    floor = min(_min_unit(inp), undiscounted_kop)
    if unit_kop < floor:
        unit_kop = floor
        warnings.append(f"Знижку обмежено мінімальною ціною одиниці ({floor / 100:.2f} грн)")
    return PricingResult(mode=mode, accuracy=accuracy, unit_price_kop=unit_kop,
                         total_price_kop=unit_kop * inp.qty, lines=lines, warnings=warnings)


def _apply_global_wholesale(inp: PricingInput, unit: Decimal, lines: list) -> Decimal:
    best = None
    for t in inp.global_wholesale:
        if inp.qty >= int(t["min_qty"]) and t.get("discount_pct") not in (None, ""):
            if best is None or int(t["min_qty"]) > int(best["min_qty"]):
                best = t
    if not best:
        return unit
    pct = dec(best["discount_pct"])
    discount = unit * pct / 100
    _add(lines, "wholesale_discount", f"Оптова знижка {pct}% від {best['min_qty']} шт. (за од.)", -discount)
    return unit - discount


def _min_unit(inp: PricingInput) -> int:
    floor = int(inp.settings["min_unit_kop"])
    if inp.override and inp.override.get("min_price_kop") is not None:
        floor = max(floor, int(inp.override["min_price_kop"]))
    return floor


def _apply_floor(inp: PricingInput, unit_kop: int, mode: str, owner_explicit: bool) -> tuple[int, list[str]]:
    """Never sell below configured minimum by accident. Explicit owner/customer prices are validated on save instead."""
    if owner_explicit:
        return unit_kop, []
    floor = _min_unit(inp)
    if unit_kop < floor:
        return floor, [f"Застосовано мінімальну ціну одиниці ({floor / 100:.2f} грн)"]
    return unit_kop, []


def _manual(inp: PricingInput, reasons: list[str], skipped: list[dict]) -> PricingResult:
    return PricingResult(mode="MANUAL_QUOTE", accuracy="UNKNOWN", unit_price_kop=None, total_price_kop=None,
                         needs_manual=True, manual_reasons=reasons or ["Недостатньо виробничих даних"],
                         skipped_modes=skipped,
                         warnings=["Ціну не розраховано: буде створено запит на ручний прорахунок"])


def _units_per_plate(inp: PricingInput, scale: Decimal, warnings: list[str]) -> tuple[int, bool]:
    """Returns (units_per_plate, fits). Unknown dimensions → 1 per plate (conservative)."""
    m, prof, pr = inp.model or {}, inp.profile or {}, inp.printer or {}
    if prof.get("units_per_plate") and scale == D1:
        return max(1, int(prof["units_per_plate"])), True
    dims = [m.get("dim_x_mm"), m.get("dim_y_mm"), m.get("dim_z_mm")]
    bed = [pr.get("bed_x_mm"), pr.get("bed_y_mm"), pr.get("bed_z_mm")]
    if any(v in (None, "") for v in dims) or any(v in (None, 0) for v in bed):
        return 1, True
    dx, dy, dz = (dec(v) * scale for v in dims)
    bx, by, bz = (dec(v) for v in bed)
    fits = (dz <= bz) and ((dx <= bx and dy <= by) or (dy <= bx and dx <= by))
    if not fits:
        warnings.append("Модель у вибраному масштабі не вміщується в робочу область принтера — потрібне розділення")
        return 1, False
    gap = dec(inp.settings["plate_gap_mm"])
    n1 = int((bx + gap) // (dx + gap)) * int((by + gap) // (dy + gap))
    n2 = int((bx + gap) // (dy + gap)) * int((by + gap) // (dx + gap))
    return max(1, n1, n2), True


def _automatic(inp: PricingInput, skipped: list[dict]) -> PricingResult | None:
    s, o, prof = inp.settings, inp.options, inp.profile
    if prof is None:
        skipped.append({"mode": "AUTOMATIC_ESTIMATE", "reason": "немає профілю друку (вага/час невідомі)"})
        return None
    if prof.get("weight_g") in (None, "") or not prof.get("print_time_seconds"):
        skipped.append({"mode": "AUTOMATIC_ESTIMATE", "reason": "у профілі бракує ваги або часу друку"})
        return None
    if inp.material is None or not inp.material.get("available"):
        skipped.append({"mode": "AUTOMATIC_ESTIMATE", "reason": f"матеріал {o['material']} недоступний"})
        return None
    if inp.printer is None:
        skipped.append({"mode": "AUTOMATIC_ESTIMATE", "reason": "не налаштовано тариф принтера"})
        return None
    pr, mat = inp.printer, inp.material
    if pr.get("supported_materials") and o["material"] not in [x.upper() for x in pr["supported_materials"]]:
        skipped.append({"mode": "AUTOMATIC_ESTIMATE", "reason": f"принтер не підтримує {o['material']}"})
        return None

    warnings: list[str] = []
    adjustments: list[str] = []
    qty = inp.qty
    scale = dec(o["scale"])
    s3 = scale ** 3
    if scale != D1:
        adjustments.append("масштаб")

    qp = s["quality_profiles"]
    base_q = (prof.get("quality") or "STANDARD").upper()
    if base_q not in qp:
        base_q = "STANDARD"
    qt = dec(qp[o["quality"]]["time_coef"]) / dec(qp[base_q]["time_coef"])
    qm = dec(qp[o["quality"]]["material_coef"]) / dec(qp[base_q]["material_coef"])
    if o["quality"] != base_q:
        adjustments.append("якість")
    sp = s["strength_profiles"][o["strength"]]
    st, sm = dec(sp["time_coef"]), dec(sp["material_coef"])
    if o["strength"] != "NORMAL":
        adjustments.append("міцність")

    density_ratio = D1
    prof_mat = (prof.get("material") or "").upper()
    if not prof_mat:
        adjustments.append("матеріал профілю невідомий")
    elif prof_mat != o["material"]:
        adjustments.append("матеріал")
        if inp.profile_material:
            density_ratio = dec(mat["density_g_cm3"]) / dec(inp.profile_material["density_g_cm3"])

    w_model = dec(prof["weight_g"])
    w_support = dec(prof.get("support_weight_g"), D0)
    grams_unit = (w_model + w_support) * s3 * qm * sm * density_ratio

    base_colors = int(prof.get("colors_count") or 1)
    extra_colors = max(0, o["colors_count"] - base_colors)
    purge_unit = dec(s["multicolor_purge_g_per_extra_color"]) * extra_colors
    if extra_colors:
        adjustments.append("кольори")
    grams_total = (grams_unit + purge_unit) * qty

    time_unit = dec(prof["print_time_seconds"]) * s3 * qt * st

    plates_per_unit = int(prof.get("plates_per_unit") or 1)
    fits = True
    if plates_per_unit > 1:
        upp = 1
        plates = plates_per_unit * qty
    else:
        upp, fits = _units_per_plate(inp, scale, warnings)
        plates = math.ceil(qty / upp)
    if not fits:
        adjustments.append("розділення моделі")
    batch = dec(s["batch_time_factor"]) if (upp > 1 and qty > 1) else D1
    print_seconds = time_unit * qty * batch
    hours = print_seconds / 3600

    lines: list[dict] = []
    fees = s["fees_kop"]

    # Material
    rate_g = dec(mat["rate_per_g_kop"]) if mat.get("rate_per_g_kop") not in (None, "") \
        else dec(mat["purchase_price_per_kg_kop"]) / 1000
    mat_coef = dec(mat["complexity_coef"]) * (dec(mat["multicolor_coef"]) if o["colors_count"] > 1 else D1)
    if inp.color and dec(inp.color.get("price_coef") or 1) != D1:
        mat_coef *= dec(inp.color["price_coef"])  # e.g. silk / metallic filament costs more
    material_cost = grams_total * rate_g * mat_coef
    if material_cost < dec(mat["min_cost_kop"]):
        material_cost = dec(mat["min_cost_kop"])
    _add(lines, "material", "Матеріал", material_cost,
         f"{grams_total.quantize(Decimal('0.1'))} г × {(rate_g / 100).quantize(Decimal('0.0001'))} грн/г × {mat_coef.normalize()}")

    # Machine + energy (no double counting: SINGLE_HOURLY rate already includes energy/depreciation)
    if pr["rate_mode"] == "SINGLE_HOURLY":
        machine = hours * dec(pr["hourly_rate_kop"] or 0)
        energy = D0
        _add(lines, "machine", "Робота обладнання", machine,
             f"{hours.quantize(Decimal('0.01'))} год × {dec(pr['hourly_rate_kop'] or 0) / 100} грн/год (тариф включає е/е та амортизацію)")
        _add(lines, "energy", "Електроенергія", D0, "включено в погодинний тариф")
    else:
        per_h = dec(pr["depreciation_rate_kop"] or 0) + dec(pr["maintenance_rate_kop"] or 0)
        machine = hours * per_h
        energy = dec(pr["average_power_w"] or 0) / 1000 * hours * dec(pr["electricity_rate_kop"] or 0)
        _add(lines, "machine", "Амортизація та обслуговування", machine, f"{hours.quantize(Decimal('0.01'))} год × {per_h / 100} грн/год")
        _add(lines, "energy", "Електроенергія", energy,
             f"{pr['average_power_w']} Вт × {hours.quantize(Decimal('0.01'))} год × {dec(pr['electricity_rate_kop'] or 0) / 100} грн/кВт·год")

    # Labour (operator time for plates + handling), never inside machine rate
    labor_rate = dec(pr.get("operator_rate_kop") or fees["labor_hourly"])
    labor_hours = (dec(s["plate_setup_minutes"]) * plates + dec(s["unit_handling_minutes"]) * qty) / 60
    labor = labor_hours * labor_rate
    _add(lines, "labor", "Робота оператора", labor, f"{labor_hours.quantize(Decimal('0.01'))} год ({plates} стіл(ів), {qty} од.)")

    # One-time preparation
    prep = dec(fees["file_preparation"])
    if prof.get("source") != "SLICED" or adjustments:
        prep += dec(fees["slicing"])
    _add(lines, "preparation", "Підготовка файлу та слайсинг", prep, "одноразово на позицію")

    # Post-processing
    post = D0
    if w_support > 0:
        post += dec(fees["support_removal_per_unit"]) * qty
    if o["post_processing"] == "BASIC":
        post += dec(fees["post_basic_per_unit"]) * qty
    elif o["post_processing"] == "PAINT":
        post += dec(fees["painting_per_unit"]) * qty
    if o["assembly"]:
        post += dec(fees["assembly_per_unit"]) * qty
    if o["personalization"]:
        post += dec(fees["personalization_per_unit"]) * qty
    _add(lines, "post_processing", "Постобробка / складання / персоналізація", post)

    pack_fee = {"NONE": 0, "STANDARD": fees["packaging_standard_per_unit"], "GIFT": fees["packaging_gift_per_unit"]}[o["packaging"]]
    packaging = dec(pack_fee) * qty
    _add(lines, "packaging", "Пакування", packaging, "за кожну одиницю")

    license_cost = D0
    if inp.purpose == "RESALE":
        lic = inp.license or {}
        if lic.get("license_cost_kop"):
            license_cost += dec(lic["license_cost_kop"]) * qty
        license_cost += dec(fees["commercial_license_per_line"])
    _add(lines, "license", "Комерційна ліцензія", license_cost)

    waste = (material_cost + machine + energy) * dec(s["defect_reserve_pct"])
    _add(lines, "waste", "Резерв на брак", waste, f"{(dec(s['defect_reserve_pct']) * 100).normalize()}% від матеріалу та машинного часу")

    other = dec(mat.get("extra_cost_kop") or 0)
    _add(lines, "other", "Інші витрати матеріалу", other)

    cost = material_cost + machine + energy + labor + prep + post + packaging + license_cost + waste + other
    _add(lines, "cost_total", "Собівартість", cost)

    if s["strategy"] == "MARKUP":
        m = dec(s["markup_rate"])
        price = cost * (D1 + m)
        _add(lines, "markup", f"Націнка {(m * 100).normalize()}%", price - cost, "Ціна = Собівартість × (1 + націнка)")
    else:
        m = dec(s["margin_rate"])
        price = cost / (D1 - m)
        _add(lines, "margin", f"Цільова маржа {(m * 100).normalize()}%", price - cost, "Ціна = Собівартість / (1 − маржа)")

    if inp.category_coef_rule and inp.category_coef_rule.get("coef"):
        c = dec(inp.category_coef_rule["coef"])
        _add(lines, "category_coef", f"Коефіцієнт категорії × {c.normalize()}", price * c - price)
        price *= c
    if inp.override and inp.override.get("custom_coef"):
        c = dec(inp.override["custom_coef"])
        _add(lines, "model_coef", f"Індивідуальний коефіцієнт × {c.normalize()}", price * c - price)
        price *= c

    unit = price / qty + _color_surcharge(inp, lines)
    unit = _apply_global_wholesale(inp, unit, lines)
    unit_kop = round_up_to(kop_ceil(unit), int(s["round_unit_to_kop"]))
    unit_kop, w = _apply_floor(inp, unit_kop, "AUTOMATIC_ESTIMATE", owner_explicit=False)
    warnings += w
    cost_kop = kop_ceil(cost)
    if unit_kop * qty < cost_kop:  # discounts must never push below cost
        unit_kop = round_up_to(-(-cost_kop // qty), int(s["round_unit_to_kop"]))
        warnings.append("Ціну піднято до рівня собівартості")

    source = prof.get("source")
    if adjustments:
        accuracy = "ROUGH_ESTIMATE"
        warnings.append("Орієнтовна оцінка: змінено " + ", ".join(adjustments) + " відносно профілю друку")
    elif source == "SLICED":
        accuracy = "SLICED_ESTIMATE"
    elif source == "PROVIDER_PROFILE":
        accuracy = "PROFILE_ESTIMATE"
    else:
        accuracy = "ROUGH_ESTIMATE"
    if not fits:
        warnings.append("Потрібна перевірка менеджером")

    return PricingResult(
        mode="AUTOMATIC_ESTIMATE", accuracy=accuracy, unit_price_kop=unit_kop, total_price_kop=unit_kop * qty,
        cost_kop=cost_kop, lines=lines, warnings=warnings, needs_manual=not fits,
        manual_reasons=[] if fits else ["Модель не вміщується в робочу область"],
        production={"grams_total": str(grams_total.quantize(Decimal("0.01"))),
                    "grams_per_unit": str((grams_unit + purge_unit).quantize(Decimal("0.01"))),
                    "print_hours": str(hours.quantize(Decimal("0.01"))), "plates": plates, "units_per_plate": upp,
                    "labor_hours": str(labor_hours.quantize(Decimal("0.01")))},
        skipped_modes=skipped)


def compute(inp: PricingInput) -> PricingResult:
    if inp.item_type not in ITEM_TYPES:
        raise PricingError("unknown item type")
    if not isinstance(inp.qty, int) or inp.qty < 1 or inp.qty > 100000:
        raise PricingError("qty must be 1..100000")
    s = inp.settings
    skipped: list[dict] = []
    reasons: list[str] = []

    if inp.item_type == "CUSTOM_MODEL":
        return _manual(inp, ["Індивідуальне проєктування — ціну встановлює менеджер"], skipped)

    for mode in s["mode_priority"]:
        if mode in s["disabled_modes"]:
            skipped.append({"mode": mode, "reason": "вимкнено адміністратором"})
            continue
        if mode == "MANUAL_QUOTE":
            break
        if mode == "CUSTOMER_SPECIFIC_PRICE":
            if inp.customer_price:
                r = _finalize_fixed(inp, mode, int(inp.customer_price["unit_price_kop"]), "MANUALLY_CONFIRMED",
                                    "Індивідуальна ціна клієнта", apply_global_wholesale=False)
                r.skipped_modes = skipped
                return r
            continue
        if mode == "CONSIGNMENT_PRICE":
            if inp.cooperation_type == "CONSIGNMENT" and inp.override and inp.override.get("consignment_price_kop") is not None:
                base_ok, why = _is_base_config(inp)
                if base_ok:
                    r = _finalize_fixed(inp, mode, int(inp.override["consignment_price_kop"]), "MANUALLY_CONFIRMED",
                                        "Ціна під реалізацію", apply_global_wholesale=False)
                    r.skipped_modes = skipped
                    return r
                skipped.append({"mode": mode, "reason": why})
            continue
        if mode == "WHOLESALE_PRICE":
            tiers = [t for t in inp.item_wholesale if inp.qty >= int(t["min_qty"]) and t.get("unit_price_kop") is not None]
            if tiers:
                base_ok, why = _is_base_config(inp)
                if base_ok:
                    t = max(tiers, key=lambda t: int(t["min_qty"]))
                    r = _finalize_fixed(inp, mode, int(t["unit_price_kop"]), "MANUALLY_CONFIRMED",
                                        f"Оптова ціна від {t['min_qty']} шт.", apply_global_wholesale=False)
                    r.skipped_modes = skipped
                    return r
                skipped.append({"mode": mode, "reason": why})
            continue
        if mode == "FIXED_PRICE":
            fixed = None
            if inp.override and inp.override.get("retail_price_kop") is not None:
                fixed = int(inp.override["retail_price_kop"])
            elif inp.item_type == "READY_PRODUCT" and inp.product and inp.product.get("price_kop") is not None:
                fixed = int(inp.product["price_kop"])
            if fixed is not None:
                base_ok, why = (True, "") if inp.item_type == "READY_PRODUCT" else _is_base_config(inp)
                if base_ok:
                    r = _finalize_fixed(inp, mode, fixed, "MANUALLY_CONFIRMED", "Фіксована ціна", apply_global_wholesale=True)
                    r.skipped_modes = skipped
                    return r
                skipped.append({"mode": mode, "reason": f"фіксована ціна діє для базової конфігурації ({why})"})
            continue
        if inp.item_type == "READY_PRODUCT":
            continue  # ready goods are priced only by explicit prices
        if mode == "CATEGORY_RATE":
            if inp.category_rule and inp.category_rule.get("unit_price_kop") is not None:
                base_ok, why = _is_base_config(inp)
                if base_ok:
                    r = _finalize_fixed(inp, mode, int(inp.category_rule["unit_price_kop"]), "ROUGH_ESTIMATE",
                                        "Тариф категорії", apply_global_wholesale=True)
                    r.skipped_modes = skipped
                    r.warnings.append("Ціна за тарифом категорії — може бути уточнена менеджером")
                    return r
                skipped.append({"mode": mode, "reason": why})
            continue
        if mode == "AUTOMATIC_ESTIMATE":
            if inp.item_type == "CUSTOMER_UPLOADED_MODEL" and inp.profile is None:
                reasons.append("Завантажений файл ще не прорахований (потрібен слайсинг)")
                continue
            if inp.override and inp.override.get("auto_locked"):
                skipped.append({"mode": mode, "reason": "автоматичний розрахунок заблоковано адміністратором"})
                reasons.append("Автоматичний розрахунок заблоковано для цієї моделі")
                continue
            r = _automatic(inp, skipped)
            if r is not None:
                return r
            reasons.append(skipped[-1]["reason"] if skipped else "Недостатньо даних")
            continue

    if inp.item_type == "READY_PRODUCT" and not reasons:
        reasons.append("Ціна товару встановлюється за запитом")
    return _manual(inp, reasons, skipped)
