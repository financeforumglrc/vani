"""Unit Converter plugin: offline conversions, no AI call."""
_LEN = {"km": 1000.0, "kilometer": 1000.0, "kilometers": 1000.0, "m": 1.0, "meter": 1.0, "meters": 1.0,
        "mi": 1609.344, "mile": 1609.344, "miles": 1609.344, "ft": 0.3048, "foot": 0.3048, "feet": 0.3048}
_MASS = {"kg": 1.0, "kilogram": 1.0, "kilograms": 1.0, "g": 0.001, "gram": 0.001, "grams": 0.001,
         "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237, "pounds": 0.45359237}
_TEMP = {"c": "C", "celsius": "C", "f": "F", "fahrenheit": "F"}
_LABELS = {"km": "km", "kilometer": "km", "kilometers": "km", "m": "m", "meter": "m", "meters": "m",
           "mi": "miles", "mile": "miles", "miles": "miles", "ft": "ft", "foot": "ft", "feet": "ft",
           "kg": "kg", "kilogram": "kg", "kilograms": "kg", "g": "g", "gram": "g", "grams": "g",
           "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb"}


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".")


def _unit(raw: str) -> str:
    return raw.strip().lower().rstrip(".")


def _convert(num: float, src: str, dst: str) -> str:
    s, d = _unit(src), _unit(dst)
    if s in _TEMP and d in _TEMP:
        c = (num - 32) * 5 / 9 if _TEMP[s] == "F" else num
        out = c * 9 / 5 + 32 if _TEMP[d] == "F" else c
        return f"{_fmt(num)}°{_TEMP[s]} = {_fmt(out)}°{_TEMP[d]}"
    for table in (_LEN, _MASS):
        if s in table and d in table:
            out = num * table[s] / table[d]
            return f"{_fmt(num)} {_LABELS.get(s, s)} = {_fmt(out)} {_LABELS.get(d, d)}"
    return f"I can't convert {src} to {dst} — those are different kinds of units."


def register(api):
    pat = (r"convert\s+(-?\d+(?:\.\d+)?)\s*(km|kilometers?|m|meters?|mi|miles?|ft|feet|foot|kg|kilograms?|g|grams?|"
           r"lbs?|pounds?|c|celsius|f|fahrenheit)\s+(?:to|in|into)\s*"
           r"(km|kilometers?|m|meters?|mi|miles?|ft|feet|foot|kg|kilograms?|g|grams?|lbs?|pounds?|c|celsius|f|fahrenheit)[?.!]*")

    @api.command(pat, name="unit convert", description="Convert units, e.g. convert 5 km to miles")
    def convert(api, ctx):
        return _convert(float(ctx.group(1)), ctx.group(2), ctx.group(3))
