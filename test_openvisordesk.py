"""Tests that need no glasses and change nothing: python test_openvisordesk.py"""
import ctypes as C
import io
import json
import math
import os
import random
import struct
import tempfile
import time
import unittest
import zlib

import displays
import main
import render
import shortcuts
import tracking as t


def motion_packet(stamp, gyro_raw, accel_raw):
    i24 = lambda v: v.to_bytes(3, "little", signed=True)
    p = b"\x01\x02\0\0" + struct.pack("<QHI", stamp, 1, 1000) + b"".join(map(i24, gyro_raw))
    p += struct.pack("<HI", 1, 1000) + b"".join(map(i24, accel_raw))
    return p.ljust(64, b"\0")


def project(matrix, x, y):
    v = (x, y, 0, 1)
    c = [sum(matrix[r * 4 + i] * v[i] for i in range(4)) for r in range(4)]
    return c[0] / c[3], c[1] / c[3], c[3]


class ControlWindow(unittest.TestCase):
    def control(self):
        control = main.Control(io.StringIO(""))     # empty input means the window has gone
        for _ in range(200):
            if control.quitting:
                break
            time.sleep(0.01)
        return control

    def test_quits_when_window_disappears(self):
        control = self.control()
        self.assertTrue(control.quitting)
        self.assertEqual(control.take(), [("quit", None)])

    def test_commands_are_checked_and_limited(self):
        control = self.control()
        control.take()
        for line in ("recenter", "set distance 99", "set gap_degrees 2.5\n", "set screens 3", "set distance x",
                     "set distance", "format c:", ""):
            control.feed(line)
        self.assertEqual(control.take(), [("recenter", None), ("distance", 4), ("gap_degrees", 2.5)])
        self.assertEqual(control.take(), [])

    def test_settings_survive_saving(self):
        original = main.CONFIG
        with tempfile.TemporaryDirectory() as folder:
            main.CONFIG = os.path.join(folder, "config.json")
            try:
                self.assertEqual(main.load_config(), main.DEFAULTS)
                main.save_config({**main.DEFAULTS, "screens": 5, "distance": 1.75})
                self.assertEqual(main.load_config(), {**main.DEFAULTS, "screens": 5, "distance": 1.75})
                self.assertEqual(os.listdir(folder), ["config.json"])
                with open(main.CONFIG, "w") as f:
                    json.dump({"screens": 50, "distance": -1}, f)
                self.assertEqual((main.load_config()["screens"], main.load_config()["distance"]), (6, 0.5))
            finally:
                main.CONFIG = original


class Shortcuts(unittest.TestCase):
    def test_round_trip(self):
        for text in ("Ctrl+Alt+Home", "Ctrl+Shift+F12", "Alt+Win+7", "Ctrl+Alt+Shift+Num3"):
            self.assertEqual(shortcuts.text_of(*shortcuts.parse(text)), text)

    def test_risky_shortcuts_are_refused(self):
        for text in ("A", "Ctrl+C", "Alt+F4", "Ctrl+Ctrl+C", "Ctrl+Alt", "", "Ctrl+Alt+Nope"):
            with self.assertRaises(ValueError):
                shortcuts.parse(text)

    def test_config_keeps_good_and_replaces_bad(self):
        original = main.CONFIG
        with tempfile.TemporaryDirectory() as folder:
            main.CONFIG = os.path.join(folder, "config.json")
            try:
                with open(main.CONFIG, "w") as f:
                    json.dump({"shortcuts": {"follow": "Ctrl+Shift+G", "quit": "Q", "recenter": 5}, "move_keys": "X",
                               "screens": 4, "sizes": [[1080, 1920], None, "big", [99999, 1], [1, 2, 3], 5, 6, 7]}, f)
                config = main.load_config()
            finally:
                main.CONFIG = original
        self.assertEqual(config["shortcuts"], {**main.DEFAULTS["shortcuts"], "follow": "Ctrl+Shift+G"})
        self.assertEqual(config["move_keys"], "Ctrl+Alt")
        self.assertEqual(main.screen_sizes(config), [(1080, 1920), (1920, 1080), (1920, 1080), (3840, 480)])
        self.assertEqual([k[2] for k in main.hotkeys(config)][-5:], [f"move {n}" for n in range(5)])


class Protocol(unittest.TestCase):
    def test_command_layout(self):
        p = t.build_command(0x19, b"\1")
        self.assertEqual((len(p), p[0]), (64, 0xAA))
        self.assertEqual(p[5:9], b"\x04\x00\x19\x01")
        self.assertEqual(struct.unpack_from("<I", p, 1)[0], zlib.crc32(p[5:9]))

    def test_reply_round_trip_and_rejects(self):
        self.assertEqual(t.parse_reply(t.build_command(0x15, b"hello")), (0x15, b"hello"))
        for bad in (b"", b"\x01" * 64, b"\xaa" + b"\xff" * 63):
            self.assertIsNone(t.parse_reply(bad))

    def test_motion_axes(self):
        stamp, gyro, accel = t.parse_motion(motion_packet(123, (1000, 2000, -3000), (0, 0, 1000)))
        self.assertEqual(stamp, 123)
        for got, want in zip(gyro, (-1, -3, 2)):
            self.assertAlmostEqual(math.degrees(got), want)
        self.assertAlmostEqual(accel[1], 9.81)
        self.assertIsNone(t.parse_motion(b"\0" * 64))
        self.assertIsNone(t.parse_motion(b"\x01\x02" + b"\0" * 62))      # zero divisor

    def test_factory_fov(self):
        k = [2600, 0, 960, 0, 2600, 540, 0, 0, 1]
        cfg = {"display": {"resolution": [1920, 1080], "k_left_display": k, "k_right_display": k}}
        self.assertAlmostEqual(t.fov_from_config(cfg), 23.47, 1)
        self.assertIsNone(t.fov_from_config({}))


class Tracking(unittest.TestCase):
    def run_fusion(self, fusion, seconds, gyro, accel=(0, 9.81, 0), noise=0.0):
        rng = random.Random(1)
        for _ in range(int(seconds * 1000)):
            fusion.update(tuple(g + rng.gauss(0, noise) for g in gyro), accel, 0.001)

    def test_turning_left_is_positive_yaw(self):
        f = t.Fusion()
        self.run_fusion(f, 1, (0, math.radians(30), 0))
        self.assertAlmostEqual(math.degrees(t.yaw_pitch(f.q)[0]), 30, 0)

    def test_drift_is_learned_at_rest(self):
        f = t.Fusion()
        bias = tuple(map(math.radians, (0.8, -1.2, 0.5)))
        self.run_fusion(f, 8, bias, noise=math.radians(0.1))
        before = t.yaw_pitch(f.q)[0]
        self.run_fusion(f, 60, bias, noise=math.radians(0.1))
        self.assertLess(abs(math.degrees(t.yaw_pitch(f.q)[0] - before)), 1.0)

    def test_start_is_levelled_from_gravity(self):
        f = t.Fusion()                      # head already looking 20 degrees up
        a = math.radians(20)
        self.run_fusion(f, 0.1, (0, 0, 0), (0, 9.81 * math.cos(a), -9.81 * math.sin(a)))
        self.assertAlmostEqual(abs(math.degrees(t.yaw_pitch(f.q)[1])), 20, 0)
        up = t.q_rotate(f.q, (0, math.cos(a), -math.sin(a)))
        self.assertAlmostEqual(up[1], 1, 4)

    def test_prediction(self):
        f = t.Fusion()
        self.run_fusion(f, 0.5, (0, 1.0, 0))
        lead = t.yaw_pitch(f.predict(0.02))[0] - t.yaw_pitch(f.q)[0]
        self.assertAlmostEqual(lead, 0.02, 3)


class Geometry(unittest.TestCase):
    def test_screen_fills_view_exactly(self):
        p = render.panel_layout([(1920, 1080)], 1, 23.5, 1.5)[0]
        w, h = p.w, p.h
        m = render.panel_matrix((1, 0, 0, 0), p.yaw, p.pitch, 1.0, 23.5, 16 / 9)
        x, y, depth = project(m, w / 2, h / 2)
        self.assertAlmostEqual(x, 1)
        self.assertAlmostEqual(y, 1)
        self.assertGreater(depth, 0)

    def test_screen_stays_put_when_head_turns(self):
        m = render.panel_matrix(t.q_from_rotvec(0, math.radians(10), 0), 0, 0, 1, 23.5, 16 / 9)
        self.assertGreater(project(m, 0, 0)[0], 0.3)        # look left: screen moves right
        m = render.panel_matrix(t.q_from_rotvec(math.radians(5), 0, 0), 0, 0, 1, 23.5, 16 / 9)
        self.assertLess(project(m, 0, 0)[1], -0.2)          # look up: screen moves down

    def test_looking_at_each_screen_centres_it(self):
        for count, columns in ((3, 3), (6, 3), (5, 3)):
            for p in render.panel_layout([(1920, 1080)] * count, columns, 23.5, 1.5):
                yaw, pitch = p.yaw, p.pitch
                head = t.q_mul(t.q_from_rotvec(0, yaw, 0), t.q_from_rotvec(pitch, 0, 0))
                x, y, _ = project(render.panel_matrix(head, yaw, pitch, 1, 23.5, 16 / 9), 0, 0)
                self.assertAlmostEqual(x, 0)
                self.assertAlmostEqual(y, 0)

    def test_first_screen_is_top_left(self):
        first = render.panel_layout([(1920, 1080)] * 6, 3, 23.5, 1)[0]
        self.assertTrue(first.yaw > 0 and first.pitch > 0)
        primary = type("D", (), dict(x=0, y=0, w=1920, h=1200))
        self.assertEqual(displays.plan_layout(primary, [(1920, 1080)] * 3, 3),
                         [(-1920, -1080), (0, -1080), (1920, -1080)])
        self.assertEqual(displays.plan_layout(primary, [(1920, 1080)] * 4, 3)[3], (0, -1080))

    def test_mixed_sizes_never_overlap(self):
        primary = type("D", (), dict(x=0, y=0, w=1920, h=1200))
        wide, tall, ultra = (1920, 1080), (1080, 1920), (3840, 1080)
        for sizes, columns in (([tall, wide, tall], 3), ([wide, ultra, wide, tall, wide, tall], 3),
                               ([ultra, wide, wide], 1), ([tall] * 6, 6), ([(1280, 720), tall], 2)):
            boxes = [(x, y, w, h) for (x, y), (w, h) in zip(displays.plan_layout(primary, sizes, columns), sizes)]
            boxes.append((0, 0, 1920, 1200))
            for i, (x, y, w, h) in enumerate(boxes):
                for X, Y, V, H in boxes[i + 1:]:
                    self.assertFalse(x < X + V and X < x + w and y < Y + H and Y < y + h, (sizes, boxes))
            # the mouse can walk from the main screen onto one of ours
            self.assertTrue(any(y + h == 0 and x < 1920 and x + w > 0 for x, y, w, h in boxes[:-1]))

    def test_mixed_sizes_keep_their_proportions_and_gap(self):
        left, middle, right = render.panel_layout([(1080, 1920), (1920, 1080), (1080, 1920)], 3, 23.5, 2)
        self.assertAlmostEqual(left.h / middle.h, 1920 / 1080)
        self.assertAlmostEqual(middle.yaw, 0)
        self.assertAlmostEqual(left.yaw, -right.yaw)
        self.assertAlmostEqual(left.yaw - math.atan(left.w / 2) - math.atan(middle.w / 2), math.radians(2))

    def test_curve_puts_every_part_equally_far_away(self):
        w = render.panel_layout([(3840, 1080)], 1, 23.5, 0, 1.0)[0].w
        for part in (-0.5, -0.2, 0, 0.5):       # same formula as the shader, with a bend of 1
            x, z = math.sin(part * w), 1 - math.cos(part * w)
            self.assertAlmostEqual(math.hypot(x, 1 - z), 1)

    def test_looking_picks_the_right_screen(self):
        panels = render.panel_layout([(1920, 1080)] * 3, 3, 23.5, 1.5)
        for distance in (1.0, 2.5):
            for degrees, expected in ((0, 1), (2, 1), (-90, None)):
                head = t.q_from_rotvec(0, math.radians(degrees), 0)
                centres = [render.centre_angles(render.panel_matrix(head, p.yaw, p.pitch, distance, 23.5, 16 / 9),
                                                23.5, 16 / 9) for p in panels]
                self.assertEqual(main.looked_at(centres, panels, distance), expected)
        head = t.q_from_rotvec(0, panels[0].yaw, 0)
        centres = [render.centre_angles(render.panel_matrix(head, p.yaw, p.pitch, 1, 23.5, 16 / 9),
                                        23.5, 16 / 9) for p in panels]
        self.assertEqual(main.looked_at(centres, panels, 1), 0)

    def drift(self, degrees_per_second, seconds, start=0.0, wobble=0.0):
        """Rest the head on one screen while the sensor drifts; return the final error in degrees."""
        view, guard, yaw = main.View(1.0), main.DriftGuard(), math.radians(start)
        panel = render.panel_layout([(1920, 1080)], 1, 23.5, 0)[0]
        for n in range(int(seconds * 60)):
            yaw += math.radians(degrees_per_second) / 60
            head = t.q_from_rotvec(0, yaw + math.radians(wobble) * math.sin(n / 20), 0)
            m = render.panel_matrix(view.relative(head), 0, 0, 1, 23.5, 16 / 9)
            guard.update(view, head, render.centre_angles(m, 23.5, 16 / 9)[0], math.atan(panel.w / 2), 1 / 60)
        return math.degrees(yaw - view.yaw)

    def test_drift_is_cancelled(self):
        self.assertLess(abs(self.drift(0.05, 300)), 1.5)            # 15 degrees without correction
        self.assertLess(abs(self.drift(-0.05, 300, wobble=0.5)), 1.5)

    def test_drift_correction_leaves_real_movement_alone(self):
        self.assertAlmostEqual(self.drift(5, 4), 20, delta=0.01)    # a slow deliberate turn
        self.assertAlmostEqual(self.drift(0, 60, start=9), 9)       # reading near the edge

    def test_focus_waits_then_grows_only_one(self):
        focus = main.Focus(3)
        for _ in range(12):
            focus.update(1, 1.5, 1 / 60)
        self.assertEqual(focus.zoom, [1, 1, 1])
        for _ in range(120):
            focus.update(1, 1.5, 1 / 60)
        self.assertAlmostEqual(focus.zoom[1], 1.5, places=2)
        self.assertEqual((focus.zoom[0], focus.zoom[2]), (1, 1))

    def test_recentre(self):
        view = main.View(1.0)
        head = t.q_mul(t.q_from_rotvec(0, 0.7, 0), t.q_from_rotvec(-0.2, 0, 0))
        view.recenter(head)
        self.assertAlmostEqual(abs(view.relative(head)[0]), 1)


class Windows(unittest.TestCase):
    def test_structure_sizes(self):
        self.assertEqual(C.sizeof(displays.DEVMODEW), 220)
        self.assertEqual(C.sizeof(displays.DISPLAY_DEVICEW), 840)
        self.assertEqual(C.sizeof(render.FRAME_INFO), 48)
        self.assertEqual(C.sizeof(render.OUTPUT_DESC), 96)
        self.assertEqual(C.sizeof(render.PARAMS), 96)
        self.assertEqual(C.sizeof(render.BLEND_DESC), 264)

    def test_text_cursor_is_visible_on_any_background(self):
        info = render.SHAPE_INFO(1, 8, 16, 1, 0, 0)
        w, h, px = render.cursor_pixels(info, b"\xff" * 8 + b"\x10" * 8)
        self.assertEqual((w, h), (8, 8))
        self.assertEqual(px[3 * 4:4 * 4], b"\xff\xff\xff\xff")
        self.assertEqual(px[2 * 4:3 * 4], b"\0\0\0\xff")


if __name__ == "__main__":
    unittest.main()
