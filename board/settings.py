"""The owner's settings: what they start as, and which values are allowed."""
import copy

from errors import Invalid

# Named rather than free colors, so every one stays readable in light and dark.
COLORS = ("gray", "blue", "teal", "green", "yellow", "orange", "red", "purple")
CARD_LABELS = ("bucket", "source", "story", "epic", "waiting", "due")
THEME_CHOICES = {
    "mode": ("system", "light", "dark"),
    "accent": COLORS,
    "font": ("system", "serif", "rounded", "mono"),
    "density": ("compact", "normal", "roomy"),
    "corners": ("square", "rounded", "round"),
    "cardWidth": ("narrow", "normal", "wide"),
}
MAX_DONE_DAYS = 365
MAX_SKIP_WORDS = 30
MAX_SKIP_WORD_LENGTH = 40
DEFAULTS = {
    "cardLabels": list(CARD_LABELS),
    "theme": {"mode": "system", "accent": "blue", "font": "system", "density": "normal",
              "corners": "rounded", "cardWidth": "normal"},
    "doneDays": 7,
    "quickAdd": {"bucketId": None, "columnId": None},
    "singleKeys": True,
    # Reading email and meetings. bucketId is where a task goes when no goal or project clearly fits.
    "capture": {"email": False, "meetings": False, "bucketId": None, "skipWords": ["interview", "performance"]},
}


def merged(current: dict, changes: dict) -> dict:
    """Return the settings with the changes applied. Raises Invalid if any value isn't allowed."""
    result = copy.deepcopy(current)
    if not isinstance(changes, dict):
        raise Invalid("Settings must be an object.")
    for name, value in changes.items():
        if name not in _CHECKS or not _CHECKS[name](value):
            raise Invalid(f"That isn't an allowed value for {name}.")
        if name in ("theme", "quickAdd", "capture"):
            result[name].update(copy.deepcopy(value))
        else:
            result[name] = copy.deepcopy(value)
    return result


def _is_one_of(value, choices):
    return isinstance(value, str) and value in choices


def _is_label_list(value):
    return (isinstance(value, list) and all(_is_one_of(name, CARD_LABELS) for name in value)
            and len(set(value)) == len(value))


def _is_theme(value):
    return isinstance(value, dict) and all(
        name in THEME_CHOICES and _is_one_of(choice, THEME_CHOICES[name]) for name, choice in value.items())


def _is_quick_add(value):
    types = {"bucketId": str, "columnId": int}
    return isinstance(value, dict) and all(
        name in types and (choice is None or type(choice) is types[name]) for name, choice in value.items())


def _is_word_list(value):
    return (isinstance(value, list) and len(value) <= MAX_SKIP_WORDS
            and all(isinstance(word, str) and word == word.strip() and 0 < len(word) <= MAX_SKIP_WORD_LENGTH
                    for word in value))


def _is_capture(value):
    checks = {
        "email": lambda choice: isinstance(choice, bool),
        "meetings": lambda choice: isinstance(choice, bool),
        "bucketId": lambda choice: choice is None or isinstance(choice, str),
        "skipWords": _is_word_list,
    }
    return isinstance(value, dict) and all(name in checks and checks[name](choice) for name, choice in value.items())


_CHECKS = {
    "cardLabels": _is_label_list,
    "theme": _is_theme,
    "doneDays": lambda value: type(value) is int and 0 <= value <= MAX_DONE_DAYS,
    "quickAdd": _is_quick_add,
    "singleKeys": lambda value: isinstance(value, bool),
    "capture": _is_capture,
}
