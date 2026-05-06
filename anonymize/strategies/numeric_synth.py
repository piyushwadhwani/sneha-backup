from __future__ import annotations

import hashlib
import random

from anonymize.config import NumericConfig


def _seeded_rng(seed_key: str) -> random.Random:
    """Create a deterministic Random instance from a string seed key."""
    digest = int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest(), 16)
    return random.Random(digest % (2**31))


class InvoiceNumericSynthesizer:
    """
    Generates synthetic, internally consistent numeric values for invoice rows.

    Relationships preserved:
      Ext Inv Val(USD)            = Qty Invoiced x Price(USD)
      EXT GM(USD)                 = Ext Inv Val(USD) - (Qty Invoiced x Std Cost(USD))
      OriginalCurrency columns    = USD columns / fx_rate
    """

    def __init__(self, config: NumericConfig) -> None:
        self._config = config

    def synthesize_row(self, seed_key: str, is_negative: bool = False) -> dict:
        rng = _seeded_rng(seed_key)
        cfg = self._config
        dp = cfg.decimal_places

        qty = rng.randint(cfg.qty_min, cfg.qty_max)
        price_usd = round(rng.uniform(cfg.price_usd_min, cfg.price_usd_max), dp)
        ext_inv_usd = round(qty * price_usd, dp)

        cost_ratio = rng.uniform(cfg.cost_ratio_min, cfg.cost_ratio_max)
        std_cost_usd = round(price_usd * cost_ratio, dp)
        ext_gm_usd = round(ext_inv_usd - qty * std_cost_usd, dp)

        fx = cfg.fx_rate
        price_orig = round(price_usd / fx, dp)
        ext_inv_orig = round(qty * price_orig, dp)
        std_cost_orig = round(std_cost_usd / fx, dp)
        ext_gm_orig = round(ext_inv_orig - qty * std_cost_orig, dp)

        sign = -1 if is_negative else 1
        return {
            "Qty Invoiced": sign * qty,
            "Price(USD)": round(sign * price_usd, dp),
            "Ext Inv Val(USD)": round(sign * ext_inv_usd, dp),
            "Std Cost(USD)": round(sign * std_cost_usd, dp),
            "EXT GM(USD)": round(sign * ext_gm_usd, dp),
            "Price(OriginalCurrency)": round(sign * price_orig, dp),
            "Ext Inv Val(OriginalCurrency)": round(sign * ext_inv_orig, dp),
            "Std Cost(OriginalCurrency)": round(sign * std_cost_orig, dp),
            "EXT GM(OriginalCurrency)": round(sign * ext_gm_orig, dp),
        }


class CostSetNumericSynthesizer:
    """
    Generates synthetic cost values for cost-set rows.

    Cost Total is kept consistent with the sum of TL component fields.
    LL (lower-level) fields are a realistic fraction of TL fields.
    """

    def __init__(self, config: NumericConfig) -> None:
        self._config = config

    def synthesize_row(self, seed_key: str) -> dict:
        rng = _seeded_rng(seed_key)
        dp = self._config.decimal_places

        mat_tl = round(rng.uniform(0.5, 200.0), dp)
        lab_tl = round(rng.uniform(0.1, 50.0), dp)
        bur_tl = round(rng.uniform(0.05, 30.0), dp)
        oh_tl = round(rng.uniform(0.1, 40.0), dp)
        sub_tl = round(rng.uniform(0.0, 20.0), dp)
        cost_total = round(mat_tl + lab_tl + bur_tl + oh_tl + sub_tl, dp)

        ll_ratio = rng.uniform(0.60, 0.85)
        mat_ll = round(mat_tl * ll_ratio, dp)
        lab_ll = round(lab_tl * ll_ratio, dp)
        bur_ll = round(bur_tl * ll_ratio, dp)
        oh_ll = round(oh_tl * ll_ratio, dp)
        sub_ll = round(sub_tl * ll_ratio, dp)

        return {
            "Cost Total": cost_total,
            "Material TL": mat_tl,
            "Labor TL": lab_tl,
            "Burden TL": bur_tl,
            "Overhead TL": oh_tl,
            "Subcontract TL": sub_tl,
            "Material LL": mat_ll,
            "Labor LL": lab_ll,
            "Burden LL": bur_ll,
            "Overhead LL": oh_ll,
            "Subcontract LL": sub_ll,
        }
