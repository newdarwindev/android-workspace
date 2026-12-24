"""Window geometry checks with synthetic phone aspect ratios."""

import itertools
import unittest

from arrange import BORDER_H, BORDER_W, cells, fitted


LAPTOP = (0, 35, 1920, 1045)
PHONES = (0.45, 0.486, 0.45, 0.446)
LANDSCAPE = tuple(1 / r for r in PHONES)


class LayoutTests(unittest.TestCase):
    def test_four_landscape_columns(self):
        for area in (LAPTOP, (0, 0, 3028, 934), (8, 30, 1600, 865)):
            pairs = cells(area, LANDSCAPE)
            self.assertEqual(len({s[0] for s, t in pairs}), 4)
            self.assertEqual(len({s[1] for s, t in pairs}), 1)
            self.assertEqual(len({t[1] for s, t in pairs}), 1)
            for (x, y, w, h), (tx, ty, tw, th) in pairs:
                self.assertEqual((x, w), (tx, tw))
                self.assertEqual(y + h, ty)
                self.assertGreaterEqual(th, 500)
                self.assertGreaterEqual(tw, 380)

    def test_rotation_and_pause(self):
        original = cells(LAPTOP, LANDSCAPE)
        mixed = cells(LAPTOP, (*LANDSCAPE[:3], PHONES[3]))
        self.assertEqual(original[:3], mixed[:3])
        screen, terminal = mixed[3]
        self.assertGreater(screen[3], screen[2])
        self.assertEqual(terminal[2], original[3][1][2])
        # Pause the tallest video in the row. Other consoles keep their size.
        paused = cells(LAPTOP, LANDSCAPE, paused={1})
        self.assertEqual(paused[:1] + paused[2:], original[:1] + original[2:])
        self.assertIsNone(paused[1][0])
        self.assertGreater(paused[1][1][3], original[1][1][3])
        self.assertEqual(cells(LAPTOP, LANDSCAPE), original)

    def test_portrait_and_terminal_only(self):
        for screen, terminal in cells(LAPTOP, PHONES):
            self.assertEqual(screen[0] + screen[2], terminal[0])
        for i, (screen, terminal) in enumerate(cells(LAPTOP, PHONES, mirrors=False)):
            self.assertIsNone(screen)
            self.assertEqual(terminal, (i * 480, 35, 480, 1045))
        self.assertEqual(cells(LAPTOP, []), [])

    def test_fit_and_separation_for_one_to_six_phones(self):
        for area in (LAPTOP, (20, 50, 1280, 970), (0, 0, 1366, 728), (0, 0, 3028, 934)):
            left, top, width, height = area
            for n in range(1, 7):
                for ratios in itertools.product((0.45, 1 / 0.486), repeat=n):
                    pairs = cells(area, ratios)
                    self.assertEqual(len(pairs), n)
                    for (screen, _), ratio in zip(pairs, ratios):
                        fw, fh = fitted(*screen[2:], ratio)
                        self.assertLessEqual(fw, screen[2])
                        self.assertLessEqual(fh, screen[3])
                        w, h = fw - BORDER_W, fh - BORDER_H
                        self.assertLessEqual(abs(w - h * ratio), max(1, ratio) / 2 + 1e-6)
                    boxes = list(itertools.chain.from_iterable(pairs))
                    self.assertEqual(sum(w * h for x, y, w, h in boxes), width * height)
                    for x, y, w, h in boxes:
                        self.assertTrue(left <= x < x + w <= left + width)
                        self.assertTrue(top <= y < y + h <= top + height)
                    for (x, y, w, h), (a, b, c, d) in itertools.combinations(boxes, 2):
                        self.assertTrue(x + w <= a or a + c <= x or y + h <= b or b + d <= y)
