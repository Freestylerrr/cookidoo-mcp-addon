"""
Guided cooking

Converts structured recipe steps to Cookidoo's step JSON. "Annotations" mark
parts of the step text: ingredients (opens the scale on the Thermomix) and
machine settings (time, temperature, speed and modes are preset).

Based on guided.py from alexandrepa/mcp-cookidoo 1.1.0 (MIT), rewritten to
produce the JSON directly, because cookidoo-api 0.17.2 has no annotations.
"""

from schemas import (
    PLACEHOLDER,
    BlendSettings,
    BrowningSettings,
    DoughSettings,
    ManualSettings,
    RiceCookerSettings,
    SteamingSettings,
    Step,
    StepSettings,
    TurboSettings,
    WarmUpSettings,
)

_WORDS = {
    "cs": {
        "speed": "rychlost",
        "soft": "rychlost míchání",
        "reverse": "zpětný chod",
        "dough": "Těsto",
        "browning": "Opékání",
        "gentle": "jemné",
        "intense": "intenzivní",
        "steaming": "Vaření v páře",
        "varoma": "Varoma",
        "simmering_basket": "varný košík",
        "varoma_and_simmering_basket": "Varoma a varný košík",
        "turbo": "Turbo",
        "rice_cooker": "Vaření rýže",
        "warm_up": "Ohřívání",
        "blend": "Mixování",
    },
    "en": {
        "speed": "speed",
        "soft": "stirring speed",
        "reverse": "reverse",
        "dough": "Dough mode",
        "browning": "Browning",
        "gentle": "gentle",
        "intense": "intense",
        "steaming": "Steaming",
        "varoma": "Varoma",
        "simmering_basket": "simmering basket",
        "varoma_and_simmering_basket": "Varoma and simmering basket",
        "turbo": "Turbo",
        "rice_cooker": "Rice cooker",
        "warm_up": "Warm up",
        "blend": "Blend",
    },
}
_ACCESSORIES = {
    "varoma": "Varoma",
    "simmering_basket": "SimmeringBasket",
    "varoma_and_simmering_basket": "VaromaAndSimmeringBasket",
}


def _format_time(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds:g} s"
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [(hours, "h"), (minutes, "min"), (secs, "s")]
    return " ".join(f"{value} {unit}" for value, unit in parts if value)


def _celsius(value: str) -> dict[str, str]:
    return {"value": value, "unit": "C"}


def _convert(settings: StepSettings, language: str) -> tuple[str, dict]:
    """Return the settings as written in the step text, and their annotation."""
    words = _WORDS.get(language.split("-")[0].lower(), _WORDS["en"])

    def speed(value: str) -> str:
        return words["soft"] if value == "soft" else f"{words['speed']} {value}"

    if isinstance(settings, ManualSettings):
        parts = [_format_time(settings.time)]
        data = {"time": settings.time, "speed": settings.speed}
        if settings.temperature == "varoma":
            parts.append("Varoma")
            data["temperature"] = {"value": "varoma"}
        elif settings.temperature is not None:
            parts.append(f"{settings.temperature} °C")
            data["temperature"] = _celsius(settings.temperature)
        if settings.reverse:
            parts.append(words["reverse"])
            data["direction"] = "CCW"
        parts.append(speed(settings.speed))
        return "/".join(parts), {"type": "TTS", "data": data}

    parts = [words[settings.mode]]
    data = {}
    if isinstance(settings, DoughSettings):
        parts.append(_format_time(settings.time))
        data = {"time": settings.time}
    elif isinstance(settings, BrowningSettings):
        parts += [
            _format_time(settings.time),
            f"{settings.temperature} °C",
            words[settings.power],
        ]
        data = {
            "time": settings.time,
            "temperature": _celsius(settings.temperature),
            "power": settings.power.capitalize(),
        }
    elif isinstance(settings, SteamingSettings):
        parts += [_format_time(settings.time), words[settings.accessory]]
        if settings.reverse:
            parts.append(words["reverse"])
        parts.append(speed(settings.speed))
        data = {
            "time": settings.time,
            "speed": settings.speed,
            "direction": "CCW" if settings.reverse else "CW",
            "accessory": _ACCESSORIES[settings.accessory],
        }
    elif isinstance(settings, TurboSettings):
        parts += [_format_time(settings.time), f"{settings.pulses}×"]
        data = {"time": settings.time, "pulseCount": settings.pulses}
    elif isinstance(settings, WarmUpSettings):
        parts += [f"{settings.temperature} °C", speed(settings.speed)]
        data = {
            "temperature": _celsius(settings.temperature),
            "speed": settings.speed,
        }
    elif isinstance(settings, BlendSettings):
        parts += [_format_time(settings.time), speed(settings.speed)]
        data = {"time": settings.time, "speed": settings.speed}
    elif not isinstance(settings, RiceCookerSettings):
        raise ValueError(f"Unsupported settings: {settings!r}")
    return "/".join(parts), {"type": "MODE", "name": settings.mode, "data": data}


def _utf16_length(text: str) -> int:
    """Cookidoo counts text positions in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def to_instruction(step: str | Step, language: str) -> dict:
    """Convert a recipe step to Cookidoo's step JSON."""
    if isinstance(step, str):
        return {"type": "STEP", "text": step}

    text = step.text
    marked: list[tuple[int, int, dict]] = []
    for settings in step.settings:
        written, annotation = _convert(settings, language)
        start = text.index(PLACEHOLDER)
        text = text.replace(PLACEHOLDER, written, 1)
        marked.append((start, start + len(written), annotation))

    for link in step.ingredients:
        start = text.find(link.text)
        if start < 0:
            raise ValueError(f"{link.text!r} is not in the step text {text!r}")
        annotation = {"type": "INGREDIENT", "data": {"description": link.ingredient}}
        marked.append((start, start + len(link.text), annotation))

    marked.sort(key=lambda item: item[0])
    for (_, end, _), (start, _, _) in zip(marked, marked[1:]):
        if start < end:
            raise ValueError(f"Overlapping settings or ingredients in step {text!r}")

    return {
        "type": "STEP",
        "text": text,
        "annotations": [
            {
                **annotation,
                "position": {
                    "offset": _utf16_length(text[:start]),
                    "length": _utf16_length(text[start:end]),
                },
            }
            for start, end, annotation in marked
        ],
    }
