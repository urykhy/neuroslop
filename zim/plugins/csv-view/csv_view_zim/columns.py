"""Size CSV table columns without depending on GTK."""

MIN_AUTO_WIDTH = 64
PREFERRED_MIN_WIDTH = 96
MIN_MANUAL_WIDTH = 32
MAX_MANUAL_WIDTH = 4096


def fit_columns(header_widths, saved, viewport):
    """Keep full headers when possible; otherwise trim the widest first."""
    widths = tuple(max(MIN_AUTO_WIDTH, width) for width in header_widths)
    auto = tuple(width for i, width in enumerate(widths) if str(i) not in saved)
    if not auto:
        return tuple(saved[str(i)] for i in range(len(widths)))

    reserved = sum(saved.get(str(i), 0) for i in range(len(widths)))
    # Allow modest horizontal scrolling rather than immediately clipping titles.
    budget = max(len(auto) * MIN_AUTO_WIDTH, viewport * 5 // 4 - reserved)
    # Give short columns extra room for cell values only if all titles still fit.
    if sum(max(PREFERRED_MIN_WIDTH, width) for width in auto) <= budget:
        return tuple(saved.get(str(i), max(PREFERRED_MIN_WIDTH, width)) for i, width in enumerate(widths))

    low, high = MIN_AUTO_WIDTH, max(auto)
    while low < high:
        cap = (low + high + 1) // 2
        if sum(min(width, cap) for width in auto) <= budget:
            low = cap
        else:
            high = cap - 1
    return tuple(saved.get(str(i), min(width, low)) for i, width in enumerate(widths))
