import unittest

import numpy as np

from glowstage import screen
from glowstage.screen import Bars, ScreenSampler, find_picture, weigh

H, W = screen.H, screen.W


def film(top=0, bottom=0, left=0, right=0, color=(200, 90, 40), noise=0, seed=1):
    """A frame with a picture of one color inside black bars (optionally with compression noise)."""
    img = np.zeros((H, W, 3), np.uint8)
    img[top:H - bottom, left:W - right] = color
    if noise:
        n = np.random.default_rng(seed).integers(0, noise + 1, img.shape)
        img = np.where(img == 0, n, img).astype(np.uint8)
    return img


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Finding(unittest.TestCase):
    def test_letterbox_21_9_in_16_9(self):
        self.assertEqual(find_picture(film(top=9, bottom=9)), (9, H - 9, 0, W))

    def test_pillarbox_4_3(self):
        self.assertEqual(find_picture(film(left=16, right=16)), (0, H, 16, W - 16))

    def test_bars_all_round(self):
        self.assertEqual(find_picture(film(8, 8, 12, 12)), (8, H - 8, 12, W - 12))

    def test_full_frame_has_no_bars(self):
        self.assertEqual(find_picture(film()), (0, H, 0, W))

    def test_noise_in_the_black_is_still_black(self):
        self.assertEqual(find_picture(film(top=9, bottom=9, noise=10)), (9, H - 9, 0, W))

    def test_subtitles_in_the_bottom_bar_do_not_cancel_the_bar(self):
        img = film(top=9, bottom=9)
        img[H - 7:H - 4, 40:90] = 255          # white text in the bar, with black below it and above it
        self.assertEqual(find_picture(img)[:2], (9, H - 9))

    def test_subtitles_at_the_very_edge_of_the_bar(self):
        img = film(top=9, bottom=9)
        img[H - 3:H - 1, 30:100] = 255
        self.assertEqual(find_picture(img)[:2], (9, H - 9))

    def test_a_dark_night_scene_inside_bars(self):
        img = film(top=9, bottom=9, color=(25, 30, 40))
        img[20:40, 50:60] = 80                 # a lit window: no row or column of the scene is black
        self.assertEqual(find_picture(img), (9, H - 9, 0, W))

    def test_a_fully_black_frame_has_no_picture(self):
        self.assertIsNone(find_picture(np.zeros((H, W, 3), np.uint8)))

    def test_a_fade_nearly_to_black_has_no_picture(self):
        self.assertIsNone(find_picture(film(color=(14, 10, 8))))
        self.assertIsNone(find_picture(film(top=9, bottom=9, color=(12, 12, 12))))

    def test_a_thin_bright_line_is_not_a_picture(self):
        img = np.zeros((H, W, 3), np.uint8)
        img[35:37] = 255
        self.assertIsNone(find_picture(img))


class Steady(unittest.TestCase):
    FULL = (0, H, 0, W)
    BOXED = (9, H - 9, 0, W)

    def setUp(self):
        self.clock = Clock()
        self.bars = Bars(self.clock)

    def run_for(self, seconds, img, step=0.1):
        crop = None
        for _ in range(int(round(seconds / step))):
            self.clock.now += step
            crop = self.bars.update(img)
        return crop

    def test_starts_with_the_whole_screen(self):
        self.assertEqual(self.bars.update(film()), self.FULL)

    def test_bars_count_only_after_they_have_held(self):
        img = film(top=9, bottom=9)
        self.assertEqual(self.run_for(screen.BAR_ENTER - 0.5, img), self.FULL)
        self.assertEqual(self.run_for(1.0, img), self.BOXED)

    def test_a_single_dark_frame_changes_nothing(self):
        letter = film(top=9, bottom=9)
        self.run_for(screen.BAR_ENTER + 1, letter)
        self.assertEqual(self.run_for(0.1, np.zeros((H, W, 3), np.uint8)), self.BOXED)
        self.assertEqual(self.run_for(0.1, film()), self.BOXED)       # nor does one odd frame
        self.assertEqual(self.run_for(1.0, letter), self.BOXED)

    def test_a_black_screen_between_scenes_keeps_the_crop(self):
        self.run_for(screen.BAR_ENTER + 1, film(top=9, bottom=9))
        self.assertEqual(self.run_for(30, np.zeros((H, W, 3), np.uint8)), self.BOXED)

    def test_a_fade_keeps_the_crop(self):
        self.run_for(screen.BAR_ENTER + 1, film(top=9, bottom=9))
        for level in (180, 120, 60, 30, 15, 8, 0):
            self.assertEqual(self.run_for(0.5, film(top=9, bottom=9, color=(level,) * 3)), self.BOXED)
        self.assertEqual(self.run_for(3, film(top=9, bottom=9, color=(0,) * 3)), self.BOXED)

    def test_bars_are_let_go_slowly(self):
        self.run_for(screen.BAR_ENTER + 1, film(top=9, bottom=9))
        self.assertEqual(self.run_for(screen.BAR_ENTER + 1, film()), self.BOXED)
        self.assertEqual(self.run_for(screen.BAR_LEAVE, film()), self.FULL)

    def test_a_flash_of_picture_in_the_bars_does_not_release_them(self):
        letter = film(top=9, bottom=9)
        self.run_for(screen.BAR_ENTER + 1, letter)
        for _ in range(5):
            self.run_for(1.0, letter)
            self.assertEqual(self.run_for(0.2, film()), self.BOXED)   # a flash of 0.2 s every second
        self.assertEqual(self.run_for(2, letter), self.BOXED)

    def test_other_bars_take_over_after_the_wait(self):
        self.run_for(screen.BAR_ENTER + 1, film(top=9, bottom=9))
        pillar = film(left=16, right=16)
        self.assertEqual(self.run_for(screen.BAR_ENTER - 0.5, pillar), self.BOXED)
        self.assertEqual(self.run_for(screen.BAR_LEAVE, pillar), (0, H, 16, W - 16))

    def test_reset_goes_back_to_the_whole_screen(self):
        self.run_for(screen.BAR_ENTER + 1, film(top=9, bottom=9))
        self.bars.reset()
        self.assertEqual(self.bars.update(film(top=9, bottom=9)), self.FULL)


class Sampling(unittest.TestCase):
    def settle(self, img):
        clock = Clock()
        bars = Bars(clock)
        out = img
        for _ in range(60):
            clock.now += 0.1
            out = bars.apply(img)
        return out

    def test_the_lights_take_the_picture_not_the_bars(self):
        img = film(left=16, right=16)
        img[:, 16:W // 2] = (250, 0, 0)         # red on the left half of the picture, blue on the right
        img[:, W // 2:W - 16] = (0, 0, 250)
        colors = weigh(self.settle(img)).colors(0.0, 1.0, 2)
        self.assertGreater(colors[0][0], 200)    # the left end of the stage is the left edge of the picture
        self.assertGreater(colors[1][2], 200)
        self.assertLess(colors[0][2], 30)
        whole = weigh(img).colors(0.0, 0.02, 1)[0]   # (from the whole screen the edge would be black)
        self.assertLess(whole.max(), 30)

    def test_the_strip_above_a_film_in_a_letterbox_is_not_dark(self):
        c = weigh(self.settle(film(top=9, bottom=9))).colors(0.0, 1.0, 8)
        self.assertTrue((c.max(axis=1) > 150).all())

    def test_a_narrow_picture_still_fills_every_slice(self):
        cropped = self.settle(film(left=44, right=44))   # a vertical video: 40 columns wide
        self.assertEqual(cropped.shape[1] % screen.COLS, 0)
        self.assertTrue((weigh(cropped).colors(0.0, 1.0, 4).max(axis=1) > 150).all())

    def test_a_full_frame_is_untouched(self):
        img = film()
        self.assertEqual(self.settle(img).shape, img.shape)


class Grabber:
    def __init__(self, clock, frame):
        self.clock, self.frame = clock, frame

    def grab(self, rect=None):
        self.clock.now += 0.1
        return self.frame

    def close(self):
        pass


class InTheSampler(unittest.TestCase):
    def run_sampler(self, skip):
        clock = Clock()
        img = film(left=16, right=16)
        img[:, 16:W - 16] = (250, 0, 0)
        mon = screen.Monitor("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), True)
        s = ScreenSampler(fps=1e6, monitors=lambda: [mon], full_screen=lambda: None,
                          grabber=lambda: Grabber(clock, img), clock=clock, skip_bars=lambda: skip)
        s._wanted_until = clock() + 8
        s._loop(Grabber(clock, img))
        return s.shot.colors(0.0, 0.03, 1)[0]

    def test_with_the_setting_on_the_edge_light_is_red(self):
        self.assertGreater(self.run_sampler(True)[0], 200)

    def test_with_the_setting_off_the_edge_light_stays_dark(self):
        self.assertLess(self.run_sampler(False).max(), 30)


if __name__ == "__main__":
    unittest.main()
