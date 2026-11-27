def experience_for_level(growth_rate: str, level: int) -> int:
    if level <= 1:
        return level
    if growth_rate == "GROWTH_FAST":
        return 4 * level**3 // 5
    if growth_rate == "GROWTH_MEDIUM_FAST":
        return level**3
    if growth_rate == "GROWTH_MEDIUM_SLOW":
        return 6 * level**3 // 5 - 15 * level**2 + 100 * level - 140
    if growth_rate == "GROWTH_SLOW":
        return 5 * level**3 // 4
    if growth_rate == "GROWTH_ERRATIC":
        if level <= 50:
            return (100 - level) * level**3 // 50
        if level <= 68:
            return (150 - level) * level**3 // 100
        if level <= 98:
            return ((1911 - 10 * level) // 3) * level**3 // 500
        return (160 - level) * level**3 // 100
    if growth_rate == "GROWTH_FLUCTUATING":
        if level <= 15:
            return ((level + 1) // 3 + 24) * level**3 // 50
        if level <= 36:
            return (level + 14) * level**3 // 50
        return (level // 2 + 32) * level**3 // 50
    raise ValueError(f"Unsupported Pokemon growth rate: {growth_rate}")
