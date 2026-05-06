from __future__ import annotations

from anonymize.config import MaskingConfig

_EMPTY_VALUES = {"", "nan", "none", "n/a", "null"}


class TextMaskingStrategy:
    """
    Deterministic text masking using sequential ID assignment.

    Identical input values always map to the same fake ID within a session.
    Mappings are kept in memory only and never written to output files.
    """

    def __init__(self, config: MaskingConfig) -> None:
        self._config = config
        # category -> {original_value: fake_id}
        self._registries: dict[str, dict[str, str]] = {}

    def _mask(self, category: str, prefix: str, value: str, width: int) -> str:
        if not isinstance(value, str):
            value = str(value)
        stripped = value.strip()
        if stripped.lower() in _EMPTY_VALUES:
            return ""
        registry = self._registries.setdefault(category, {})
        if stripped not in registry:
            idx = len(registry) + 1
            registry[stripped] = f"{prefix}_{idx:0{width}d}"
        return registry[stripped]

    def mask_customer(self, value: str) -> str:
        return self._mask("customer", self._config.customer_prefix, value, self._config.id_width)

    def mask_user(self, value: str) -> str:
        return self._mask("user", self._config.user_prefix, value, self._config.id_width)

    def mask_invoice(self, value: str) -> str:
        return self._mask("invoice", self._config.invoice_prefix, value, self._config.order_id_width)

    def mask_order(self, value: str) -> str:
        return self._mask("order", self._config.order_prefix, value, self._config.order_id_width)

    def mask_item(self, value: str) -> str:
        return self._mask("item", self._config.item_prefix, value, self._config.id_width)

    def mask_location(self, value: str) -> str:
        return self._mask("location", self._config.location_prefix, value, self._config.id_width)

    def mask_costset(self, value: str) -> str:
        return self._mask("costset", self._config.costset_prefix, value, self._config.id_width)

    def mask_generic(self, value: str, category: str = "generic", prefix: str = "VAL", width: int = 4) -> str:
        return self._mask(category, prefix, value, width)
