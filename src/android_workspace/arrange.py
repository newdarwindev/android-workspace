"""Place each phone and its terminal using the work area, independent of prior resizes."""
import math

BORDER_W = 10
BORDER_H = 36


def fitted(max_w, max_h, ratio):
    """Fit video content, then add the XFWM frame back once."""
    w = max(1, max_w - BORDER_W)
    h = max(1, max_h - BORDER_H)
    if w / h < ratio:
        h = max(1, round(w / ratio))
    else:
        w = max(1, round(h * ratio))
    return w + BORDER_W, h + BORDER_H


def pair(tile, ratio, gap):
    x, y, w, h = tile
    # Tall phone screens sit beside their terminal. Leave usable columns even
    # at laptop resolutions. Center shorter mirrors in the same full-height tile.
    limit = max(128, w - 405 - gap)
    if ratio <= 1:
        sw, sh = fitted(min(limit, round(w * 0.50)), h, ratio)
    else:
        # Landscape goes above the terminal in a narrow column. Wide tiles
        # use the side-by-side layout when it gives more usable video area.
        sw, sh = fitted(min(limit, round(w * .70)), h, ratio)
        stacked = fitted(w, max(1, h - 390 - gap), ratio)
        if stacked[0] > sw and stacked[1] >= 155:
            sw, sh = stacked
            return ((x + (w - sw) // 2, y, sw, sh), (x, y + sh + gap, w, h - sh - gap))
    return ((x, y + (h - sh) // 2, sw, sh), (x + sw + gap, y, w - sw - gap, h))


def cells(area, ratios, *, mirrors=True):
    x, y, width, height = area
    count = len(ratios)
    if not count:
        return []
    # Prefer full-height layouts with up to four phones across a wide display.
    # Equalize rows, so four devices never form a row of three and a lone fourth.
    capacity = max(1, width // (620 if mirrors else 455))
    rows = math.ceil(count / capacity)
    cols = math.ceil(count / rows)
    if rows > max(1, height // 405):
        capacity = max(capacity, width // (565 if mirrors else 410))
        rows = math.ceil(count / capacity)
        cols = math.ceil(count / rows)
    gap = 10 if width > 1100 else 6
    result = []
    for i, ratio in enumerate(ratios):
        row, col = divmod(i, cols)
        in_row = min(count - row * cols, cols)
        left = x + width * col // in_row + gap
        top = y + height * row // rows + gap
        right = x + width * (col + 1) // in_row - gap
        bottom = y + height * (row + 1) // rows - gap
        tile = left, top, right - left, bottom - top
        result.append(pair(tile,ratio,gap) if mirrors else (None,tile))
    return result
