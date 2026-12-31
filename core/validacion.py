MAX_BIGINT = 9_223_372_036_854_775_807


def parse_positive_id(value):
    """Devuelve un entero positivo decimal ASCII dentro del rango BIGINT de PostgreSQL, o None."""
    raw = (value or "").strip()
    if not raw or not (raw.isascii() and raw.isdigit()):
        return None
    parsed = int(raw)
    if parsed <= 0 or parsed > MAX_BIGINT:
        return None
    return parsed
