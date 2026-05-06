from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class MaskingConfig:
    customer_prefix: str = "CUSTOMER"
    user_prefix: str = "USER"
    invoice_prefix: str = "INV"
    order_prefix: str = "SO"
    item_prefix: str = "ITEM"
    location_prefix: str = "LOC"
    costset_prefix: str = "COSTSET"
    id_width: int = 4
    order_id_width: int = 6


@dataclass
class NumericConfig:
    qty_min: int = 10
    qty_max: int = 5000
    price_usd_min: float = 0.10
    price_usd_max: float = 500.00
    cost_ratio_min: float = 0.50
    cost_ratio_max: float = 0.90
    decimal_places: int = 2
    fx_rate: float = 1.35


@dataclass
class OutputConfig:
    base_dir: str = "data/anonymized_raw_temp"
    overwrite: bool = False
    filename_prefix: str = "anonymized_"


@dataclass
class AnonymizationConfig:
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    numeric: NumericConfig = field(default_factory=NumericConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    log_dir: str = "logs/anonymize"

    @classmethod
    def from_yaml(cls, path: Path) -> "AnonymizationConfig":
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        cfg = cls()
        if "masking" in data:
            for k, v in data["masking"].items():
                if hasattr(cfg.masking, k):
                    setattr(cfg.masking, k, v)
        if "numeric" in data:
            for k, v in data["numeric"].items():
                if hasattr(cfg.numeric, k):
                    setattr(cfg.numeric, k, v)
        if "output" in data:
            for k, v in data["output"].items():
                if hasattr(cfg.output, k):
                    setattr(cfg.output, k, v)
        if "log_dir" in data:
            cfg.log_dir = data["log_dir"]
        return cfg

    @classmethod
    def default(cls) -> "AnonymizationConfig":
        config_path = Path("config/anonymization.yaml")
        if config_path.is_file():
            return cls.from_yaml(config_path)
        return cls()
