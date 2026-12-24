"""Place each phone and its terminal using the work area, independent of prior resizes."""
import math

BORDER_W = 10
BORDER_H = 36
CONSOLE_WIDTH = 405
CONSOLE_HEIGHT = 390


def fitted(max_w, max_h, ratio):
    """Fit video content, then add the XFWM frame back once."""
    w = max(1, max_w - BORDER_W)
    h = max(1, max_h - BORDER_H)
    if w / h < ratio:
        h = max(1, round(w / ratio))
    else:
        w = max(1, round(h * ratio))
    return w + BORDER_W, h + BORDER_H


def pair(tile, ratio):
    """Pick the split from the native video size. scrcpy fits it inside the frame."""
    x, y, w, h = tile
    # In a tall, narrow column even a rotated portrait phone must leave
    # enough width for its shell. Limit portrait video to half the column.
    limit = max(128, w - CONSOLE_WIDTH)
    side = fitted(min(limit, round(w * (0.50 if ratio <= 1 else 0.70))), h, ratio)
    if ratio > 1 or w < CONSOLE_WIDTH + 150:
        above = h - CONSOLE_HEIGHT
        if ratio <= 1:
            above = min(above, h // 2)
        sw, sh = fitted(w, above, ratio)
        if sh >= 155 and (sw > side[0] or ratio <= 1):
            return (x, y, w, sh), (x, y + sh, w, h - sh)
    sw = side[0]
    return (x, y, sw, h), (x + sw, y, w - sw, h)


def cells(area, ratios, *, mirrors=True, paused=()):
    """Return (mirror, console) frames in device order, including paused slots."""
    x, y, width, height = area
    count = len(ratios)
    if not count:
        return []
    # Landscape video can share the width of the console below it. A single
    # rotation in a row of four should not move all the other phones.
    if not mirrors:
        preferred, minimum = 455, 410
    elif sum(r > 1 for r in ratios) * 2 >= count:
        preferred, minimum = 400, 400
    else:
        preferred, minimum = 620, 565
    capacity = max(1, width // preferred)
    rows = math.ceil(count / capacity)
    if rows > max(1, height // 405):
        capacity = max(capacity, width // minimum)
        rows = math.ceil(count / capacity)
    cols = math.ceil(count / rows)
    result = []
    for start in range(0, count, cols):
        row = start // cols
        in_row = min(count - start, cols)
        top = y + height * row // rows
        bottom = y + height * (row + 1) // rows
        stacked = []
        for col in range(in_row):
            i = start + col
            left = x + width * col // in_row
            right = x + width * (col + 1) // in_row
            tile = left, top, right - left, bottom - top
            if not mirrors:
                result.append((None, tile))
                continue
            screen, terminal = pair(tile, ratios[i])
            # Keep the row's baseline stable while a mirror is paused.
            result.append((None, tile) if i in paused else (screen, terminal))
            if ratios[i] > 1 and terminal[1] > top:
                stacked.append((i, terminal[1]))
        # Align the title bars below screens of different aspect ratios
        # without stretching the video.
        if stacked:
            edge = max(y for _, y in stacked)
            for i, _ in stacked:
                screen, (left, _, w, _) = result[i]
                if screen is not None:
                    result[i] = (left, top, w, edge - top), (left, edge, w, bottom - edge)
    return result
