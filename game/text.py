import re


def display_constant(value: str, prefix: str = "") -> str:
    return " ".join(
        word.capitalize() for word in value.removeprefix(prefix).split("_")
    )


def display_constant_with_numbers(value: str, prefix: str = "") -> str:
    return re.sub(r"(?<=\D)(?=\d)", " ", display_constant(value, prefix))


def display_species(species: str) -> str:
    return display_constant(species, "SPECIES_")


def display_species_with_numbers(species: str) -> str:
    return display_constant_with_numbers(species, "SPECIES_")


def normalize_map_name(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.removeprefix("MAP_").upper())
