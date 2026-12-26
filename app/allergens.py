"""Canonical allergen names shared by signup, profile edits, and chat parsing."""

from __future__ import annotations

import re

ALLERGEN_SYNONYMS = {
    "dairy": ("dairy", "milk", "lactose", "cheese", "butter", "cream", "ghee", "yogurt", "curd"),
    "gluten": ("gluten", "wheat", "barley", "rye"),
    "soy": ("soy", "soya", "soybean"),
    "peanut": ("peanut", "peanuts", "groundnut", "groundnuts", "arachis"),
    "tree_nut": ("tree nut", "tree nuts", "cashew", "almond", "walnut", "pistachio", "hazelnut", "pecan"),
    "egg": ("egg", "eggs"),
    "shellfish": ("shellfish", "prawn", "prawns", "shrimp", "crab", "lobster", "crayfish"),
}
ALLERGENS = tuple(ALLERGEN_SYNONYMS)
_ALIAS_TO_CANONICAL = {alias.replace(" ", "_"): canonical for canonical, aliases in ALLERGEN_SYNONYMS.items() for alias in (*aliases, canonical.replace("_", " "))}
_ALIAS_TO_CANONICAL["nuts"] = "nuts"


def normalize_allergen(value: str) -> str:
    text = "_".join(value.strip().casefold().replace("-", " ").split())
    if text == "nuts":
        return "nuts"
    try:
        return _ALIAS_TO_CANONICAL[text]
    except KeyError as exc:
        raise ValueError(f"Unrecognized allergen '{value}'. Choose from: {', '.join(ALLERGENS)} (or a clear synonym).") from exc


def allergens_covered(value: str) -> set[str]:
    canonical = normalize_allergen(value)
    return {"peanut", "tree_nut"} if canonical == "nuts" else {canonical}


def extract_chat_allergens(message: str) -> set[str]:
    text = message.casefold()
    found: set[str] = set()
    negation = r"(?:\bno\b|\bwithout\b|\bavoid\b|\ballergic(?:\s+to)?\b|\ballergy(?:\s+to)?\b|\bintolerant\b|\bintolerance\b|\bcan't\s+have\b|\bcannot\s+have\b)"
    for canonical, aliases in ALLERGEN_SYNONYMS.items():
        for alias in (*aliases, canonical.replace("_", " "), *( ("nuts",) if canonical in {"peanut", "tree_nut"} else () )):
            term = re.escape(alias)
            match = re.search(rf"\b{term}\b", text)
            if match and (re.search(negation, text[max(0, match.start() - 60):match.start()])
                          or re.search(negation, text[match.end():match.end() + 25])):
                found.add(canonical)
                break
    return found
