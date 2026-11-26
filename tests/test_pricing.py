"""Pure Pricing Engine tests — no DB."""
import json
from decimal import Decimal

import pytest

from app.pricing import DEFAULT_SETTINGS, PricingError, PricingInput, compute, normalize_options, validate_settings

MAT = {"id": 1, "code": "PLA", "purchase_price_per_kg_kop": 65000, "rate_per_g_kop": None, "density_g_cm3": "1.24",
       "complexity_coef": "1", "multicolor_coef": "1", "min_cost_kop": 0, "extra_cost_kop": 0, "available": 1}
PRINTER = {"id": 1, "rate_mode": "SINGLE_HOURLY", "hourly_rate_kop": 2500, "operator_rate_kop": 15000, "supported_materials": [],
           "bed_x_mm": 256, "bed_y_mm": 256, "bed_z_mm": 256}
PROFILE = {"id": 1, "source": "SLICED", "material": "PLA", "quality": "STANDARD", "weight_g": "100", "support_weight_g": "0",
           "print_time_seconds": 3600 * 4, "plates_per_unit": 1, "colors_count": 1}


def settings(**kw):
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    s.update(kw)
    return validate_settings(s)


def inp(**kw):
    base = dict(settings=settings(), item_type="EXTERNAL_MODEL", qty=1, options=normalize_options({}), model={"id": 1, "material": "PLA"},
                profile=dict(PROFILE), material=dict(MAT), profile_material=dict(MAT), printer=dict(PRINTER))
    base.update(kw)
    return PricingInput(**base)


def test_markup_formula_exact():
    r = compute(inp())
    assert r.mode == "AUTOMATIC_ESTIMATE" and r.accuracy == "SLICED_ESTIMATE"
    lines = {l["code"]: l["amount_kop"] for l in r.lines}
    # material 100 g × 0.65 грн = 65 грн; machine 4 h × 25 = 100 грн; energy included in single rate
    assert lines["material"] == 6500 and lines["machine"] == 10000 and lines["energy"] == 0
    # labour: (10 min plate + 2 min unit)/60 × 150 грн = 30 грн
    assert lines["labor"] == 3000
    cost = lines["cost_total"]
    assert lines["markup"] == pytest.approx(cost * 0.8, abs=1)
    assert r.unit_price_kop % 100 == 0 and r.unit_price_kop >= cost * 1.8


def test_margin_is_not_markup():
    a = compute(inp(settings=settings(strategy="MARKUP", markup_rate="0.5")))
    b = compute(inp(settings=settings(strategy="MARGIN", margin_rate="0.5")))
    cost = next(l["amount_kop"] for l in a.lines if l["code"] == "cost_total")
    assert a.unit_price_kop == pytest.approx(cost * 1.5, abs=100)   # cost × (1 + 0.5)
    assert b.unit_price_kop == pytest.approx(cost * 2.0, abs=100)   # cost / (1 − 0.5)


def test_no_double_energy_in_detailed_mode():
    p = dict(PRINTER, rate_mode="DETAILED", hourly_rate_kop=9999999, depreciation_rate_kop=1000, maintenance_rate_kop=200,
             average_power_w=200, electricity_rate_kop="500")
    r = compute(inp(printer=p))
    lines = {l["code"]: l["amount_kop"] for l in r.lines}
    assert lines["machine"] == 4 * 1200          # hourly_rate ignored in DETAILED mode
    assert lines["energy"] == 400                # 0.2 kW × 4 h × 5 грн


def test_missing_data_is_manual_not_zero():
    r = compute(inp(profile=None))
    assert r.mode == "MANUAL_QUOTE" and r.unit_price_kop is None and r.accuracy == "UNKNOWN" and r.needs_manual


def test_batch_not_linear_and_wholesale_floor():
    one = compute(inp(qty=1))
    many = compute(inp(qty=50, model={"id": 1, "material": "PLA", "dim_x_mm": "40", "dim_y_mm": "40", "dim_z_mm": "30"}))
    assert many.production["units_per_plate"] > 1
    assert many.unit_price_kop < one.unit_price_kop          # one-time costs and plates amortised
    assert many.unit_price_kop * 50 >= many.cost_kop          # never below cost


def test_adjusted_params_downgrade_accuracy():
    r = compute(inp(options=normalize_options({"scale": "1.5"})))
    assert r.accuracy == "ROUGH_ESTIMATE"
    r2 = compute(inp(options=normalize_options({"material": "PETG"}), material=dict(MAT, code="PETG", density_g_cm3="1.27")))
    assert r2.accuracy == "ROUGH_ESTIMATE"


def test_priority_fixed_over_auto_and_base_config_only():
    ov = {"id": 1, "retail_price_kop": 25000, "auto_locked": 0}
    assert compute(inp(override=ov)).mode == "FIXED_PRICE"
    r = compute(inp(override=ov, options=normalize_options({"scale": "2"})))
    assert r.mode == "AUTOMATIC_ESTIMATE"   # fixed price only for base configuration


def test_discount_never_below_min_unit():
    ov = {"id": 1, "retail_price_kop": 4000}
    tiers = [{"min_qty": 10, "discount_pct": "50"}]
    r = compute(inp(qty=10, override=ov, global_wholesale=tiers))
    assert r.unit_price_kop == 3000  # 40 грн −50% = 20 → floored to min_unit 30 грн


def test_auto_locked_goes_manual():
    r = compute(inp(override={"id": 1, "auto_locked": 1}))
    assert r.mode == "MANUAL_QUOTE"


def test_settings_validation():
    with pytest.raises(PricingError):
        settings(margin_rate="1")
    with pytest.raises(PricingError):
        settings(mode_priority=["MANUAL_QUOTE", "FIXED_PRICE"])
    with pytest.raises(PricingError):
        settings(disabled_modes=["MANUAL_QUOTE"])


def test_options_validation():
    with pytest.raises(PricingError):
        normalize_options({"scale": "10"})
    with pytest.raises(PricingError):
        normalize_options({"quality": "ULTRA"})
    assert normalize_options({"scale": "1.50"})["scale"] == str(Decimal("1.5"))
