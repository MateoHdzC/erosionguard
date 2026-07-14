def decide(enabled, region, urgent):
    if enabled:
        if region == "north":
            return "north"
        if urgent:
            return "priority"
    return "default"
