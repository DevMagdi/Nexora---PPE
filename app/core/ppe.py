from __future__ import annotations

import re

# OpenCV BGR: equipment gold, people neutral, explicit violations red.
GOLD_BGR = (39, 162, 201)
TEXT_BGR = (232, 232, 232)
DANGER_BGR = (85, 85, 229)

# The complete, closed industrial vocabulary used by inference, APIs and workers.
CANONICAL_CLASS_NAMES: tuple[str, ...] = (
    "Person",
    "Hardhat",
    "NO-Hardhat",
    "Safety Vest",
    "NO-Safety Vest",
    "Gloves",
    "NO-Gloves",
    "Safety Boots",
    "NO-Boot",
    "Goggles",
    "NO-Goggles",
)

# The product's complete class vocabulary as a checkpoint names it: the thirteen names a
# checkpoint must carry to be able to display and alert on every industrial rule. A
# checkpoint may carry fewer (the shipped one does, see SHIPPED_MODEL_CLASSES) and still
# serve; what it cannot do is raise a rule whose negative class it does not emit, and
# ``capability_report`` is what states that per rule.
PRODUCT_MODEL_CLASSES: tuple[str, ...] = (
    "Hardhat",
    "NO-Hardhat",
    "Safety Vest",
    "NO-Safety Vest",
    "Mask",
    "NO-Mask",
    "Person",
    "Gloves",
    "NO-Gloves",
    "Safety Boots",
    "NO-Safety Boots",
    "Goggles",
    "NO-Goggles",
)
EXPECTED_MODEL_CLASSES: tuple[str, ...] = PRODUCT_MODEL_CLASSES
IGNORED_MODEL_CLASSES: tuple[str, ...] = ("Mask", "NO-Mask")

# The class vocabulary of the checkpoint that ships as Model/ppe.pt, in the checkpoint's
# own id order (the 7 October 2026 export, sha256 8ea2dc10...). It is named here so the
# product can state, per rule, what the shipped weights can and cannot do; the loader maps
# by name and never by id, because this checkpoint's Person is id 8 while the thirteen-name
# vocabulary puts it at id 6.
SHIPPED_MODEL_CLASSES: tuple[str, ...] = (
    "Excavator",
    "Gloves",
    "Hardhat",
    "Ladder",
    "Mask",
    "NO-Hardhat",
    "NO-Mask",
    "NO-Safety Vest",
    "Person",
    "SUV",
    "Safety Cone",
    "Safety Vest",
    "bus",
    "dump truck",
    "fire hydrant",
    "machinery",
    "mini-van",
    "sedan",
    "semi",
    "trailer",
    "truck and trailer",
    "truck",
    "van",
    "vehicle",
    "wheel loader",
)

# Checkpoint classes the product deliberately drops, keyed by ``class_key`` so the reason
# survives a respelling. A name that is neither mapped to a product class nor listed here
# is reported as undeclared rather than dropped quietly: that is the case where a renamed
# PPE class could disappear without a single visible symptom.
DROPPED_MODEL_CLASSES: dict[str, str] = {
    "mask": "non-industrial class: the product ignores mask at display and rule level",
    "no mask": "non-industrial class: the product ignores mask at display and rule level",
    "excavator": "plant and vehicle class: not a PPE item the product speaks",
    "ladder": "not a PPE item the product speaks",
    "safety cone": "not a PPE item the product speaks",
    "machinery": "plant and vehicle class: not a PPE item the product speaks",
    "fire hydrant": "not a PPE item the product speaks",
    "suv": "plant and vehicle class: not a PPE item the product speaks",
    "bus": "plant and vehicle class: not a PPE item the product speaks",
    "dump truck": "plant and vehicle class: not a PPE item the product speaks",
    "mini van": "plant and vehicle class: not a PPE item the product speaks",
    "sedan": "plant and vehicle class: not a PPE item the product speaks",
    "semi": "plant and vehicle class: not a PPE item the product speaks",
    "trailer": "plant and vehicle class: not a PPE item the product speaks",
    "truck and trailer": "plant and vehicle class: not a PPE item the product speaks",
    "truck": "plant and vehicle class: not a PPE item the product speaks",
    "van": "plant and vehicle class: not a PPE item the product speaks",
    "vehicle": "plant and vehicle class: not a PPE item the product speaks",
    "wheel loader": "plant and vehicle class: not a PPE item the product speaks",
}

_SEPARATOR = re.compile(r"[\s_-]+")


def class_key(name: str) -> str:
    return _SEPARATOR.sub(" ", str(name or "").strip().casefold())


def is_ignored_model_class(name: str) -> bool:
    """True for checkpoint classes intentionally excluded from the product."""
    return class_key(name) in {class_key(item) for item in IGNORED_MODEL_CLASSES}


_ALIASES: dict[str, tuple[str, ...]] = {
    "Person": ("worker", "people", "person"),
    "Hardhat": ("hard hat", "helmet", "safety helmet", "hardhat"),
    "NO-Hardhat": ("no hard hat", "no helmet", "no safety helmet", "no_helmet", "no-helmet"),
    "Safety Vest": ("vest", "safetyvest", "safety vest"),
    "NO-Safety Vest": ("no vest", "no safetyvest", "no_vest", "no-vest", "no safety vest"),
    "Gloves": ("glove", "hand gloves", "hand glove", "safety gloves"),
    "NO-Gloves": (
        "no glove",
        "no hand gloves",
        "no hand glove",
        "no safety gloves",
        "no_gloves",
        "no-gloves",
    ),
    "Safety Boots": ("boot", "boots", "safety boot", "safety boots", "safety shoes"),
    "NO-Boot": (
        "no boot",
        "no boots",
        "no safety boot",
        "no safety boots",
        "no safety shoes",
        "no_boot",
        "no-boots",
        "no_boots",
    ),
    "Goggles": ("goggle", "safety glasses", "eye protection"),
    "NO-Goggles": (
        "no goggle",
        "no safety glasses",
        "no eye protection",
        "no_goggles",
        "no-goggles",
    ),
}
CANONICAL_BY_KEY = {
    class_key(alias): canonical
    for canonical, aliases in _ALIASES.items()
    for alias in (canonical, *aliases)
}


def canonical_class_name(name: str) -> str:
    """Unknown classes never enter the industrial vocabulary."""
    return CANONICAL_BY_KEY.get(class_key(name), "")


def is_negative_class(name: str) -> bool:
    return canonical_class_name(name).startswith("NO-")


PPE_CLASSES: dict[str, dict[str, str]] = {
    "helmet": {
        "positive": "Hardhat",
        "negative": "NO-Hardhat",
        "label_ar": "خوذة أمان",
        "label_en": "Hardhat",
    },
    "vest": {
        "positive": "Safety Vest",
        "negative": "NO-Safety Vest",
        "label_ar": "سترة عاكسة",
        "label_en": "Safety Vest",
    },
    "gloves": {
        "positive": "Gloves",
        "negative": "NO-Gloves",
        "label_ar": "قفازات عمل",
        "label_en": "Gloves",
    },
    "boots": {
        "positive": "Safety Boots",
        "negative": "NO-Boot",
        "label_ar": "حذاء أمان",
        "label_en": "Safety Boots",
    },
    "goggles": {
        "positive": "Goggles",
        "negative": "NO-Goggles",
        "label_ar": "نظارات واقية",
        "label_en": "Goggles",
    },
}
DEFAULT_ENABLED = ("helmet", "vest")


def default_enabled() -> list[str]:
    return list(DEFAULT_ENABLED)


def sanitize_enabled_classes(value: list[str] | None) -> list[str]:
    if value is None:
        return default_enabled()
    if not isinstance(value, list) or not value:
        raise ValueError("Select at least one industrial PPE rule")
    if any(not isinstance(key, str) or key not in PPE_CLASSES for key in value):
        raise ValueError("Unsupported PPE rule; use helmet, vest, gloves, boots or goggles")
    return list(dict.fromkeys(value))


def display_classes(enabled: list[str]) -> set[str]:
    names = {"Person"}
    for key in sanitize_enabled_classes(enabled):
        names.update((PPE_CLASSES[key]["positive"], PPE_CLASSES[key]["negative"]))
    return names


def ppe_meta() -> dict:
    return {
        "scope": "industrial",
        "items": [
            {"key": key, "label_ar": cfg["label_ar"], "label_en": cfg["label_en"]}
            for key, cfg in PPE_CLASSES.items()
        ],
        "default_enabled": default_enabled(),
        "allowed": list(PPE_CLASSES),
        "classes": list(CANONICAL_CLASS_NAMES),
    }


def supported_negative_rules(class_names: dict[int, str] | list[str]) -> frozenset[str]:
    names = class_names.values() if isinstance(class_names, dict) else class_names
    canonical = {canonical_class_name(name) for name in names}
    return frozenset(key for key, pair in PPE_CLASSES.items() if pair["negative"] in canonical)


def capability_report(class_names: dict[int, str] | list[str] | None) -> dict:
    """What this checkpoint can and cannot do, derived from the names it emits.

    The report exists because a rule that can never fire looks exactly like a rule that
    fires correctly: both show a zero. Every statement here is computed from the loaded
    class names, never written by hand, so a swapped checkpoint cannot leave a document
    or a screen claiming a capability the weights do not have.

    A checkpoint class is either mapped to a product class, dropped with a stated reason,
    or undeclared. Undeclared is the dangerous case - a renamed PPE class would otherwise
    vanish behind a log line - so it is a first-class field rather than a warning.
    """
    if class_names is None:
        return {
            "capabilities_known": False,
            "checkpoint_class_count": None,
            "product_classes": list(CANONICAL_CLASS_NAMES),
            "mapped_classes": {},
            "dropped_classes": {},
            "undeclared_classes": [],
            "missing_product_classes": list(CANONICAL_CLASS_NAMES),
            "rules": {},
            "rules_that_cannot_alert": [],
            "rules_that_cannot_display": [],
        }

    names = list(class_names.values()) if isinstance(class_names, dict) else list(class_names)
    mapped: dict[str, str] = {}
    dropped: dict[str, str] = {}
    undeclared: list[str] = []
    for name in names:
        canonical = canonical_class_name(name)
        if canonical:
            mapped[str(name)] = canonical
        elif class_key(name) in DROPPED_MODEL_CLASSES:
            dropped[str(name)] = DROPPED_MODEL_CLASSES[class_key(name)]
        else:
            undeclared.append(str(name))

    loaded = set(mapped.values())
    rules: dict[str, dict] = {}
    for key, pair in PPE_CLASSES.items():
        positive, negative = pair["positive"] in loaded, pair["negative"] in loaded
        rules[key] = {
            "positive_class": pair["positive"],
            "negative_class": pair["negative"],
            "positive_supported": positive,
            "negative_supported": negative,
            "can_alert": negative,
            "can_display": positive,
        }

    return {
        "capabilities_known": True,
        "checkpoint_class_count": len(names),
        "product_classes": list(CANONICAL_CLASS_NAMES),
        "mapped_classes": mapped,
        "dropped_classes": dropped,
        "undeclared_classes": undeclared,
        "missing_product_classes": [name for name in CANONICAL_CLASS_NAMES if name not in loaded],
        "rules": rules,
        "rules_that_cannot_alert": [key for key, rule in rules.items() if not rule["can_alert"]],
        "rules_that_cannot_display": [
            key for key, rule in rules.items() if not rule["can_display"]
        ],
    }
