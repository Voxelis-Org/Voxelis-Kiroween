"""Build the public demo's fictional room and camera path. Uses no footage or GPU."""

from __future__ import annotations

import argparse
import json
import math
import random
import struct
from pathlib import Path

SH_DC = 0.28209479177387814
PROPERTIES = (
    "x y z f_dc_0 f_dc_1 f_dc_2 opacity scale_0 scale_1 scale_2 rot_0 rot_1 rot_2 rot_3"
).split()


def inside_arch(x, y, center, base, shoulder, radius):
    return (y >= base and abs(x - center) <= radius
            and (y <= shoulder or math.hypot(x - center, y - shoulder) <= radius))


class Room:
    def __init__(self):
        self.random = random.Random(2796)
        self.vertices = []

    def splat(self, point, size, color, opacity=2.6, shade=1.0, noise=0.028):
        x, y, z = point
        variation = self.random.uniform(-noise, noise)
        rgb = [max(0, min(1, channel * shade / 255 + variation)) for channel in color]
        self.vertices.append((
            -x, -y, z, *((channel - 0.5) / SH_DC for channel in rgb),
            opacity, *(math.log(axis) for axis in size), 1, 0, 0, 0,
        ))

    def box(self, low, high, color, spacing=0.082):
        """Sample the top and vertical faces, using thin Gaussians across each surface."""
        for normal, sides in enumerate(((0, 1), (1,), (0, 1))):
            u, v = [axis for axis in range(3) if axis != normal]
            nx = max(1, math.ceil((high[u] - low[u]) / spacing))
            ny = max(1, math.ceil((high[v] - low[v]) / spacing))
            dx, dy = (high[u] - low[u]) / nx, (high[v] - low[v]) / ny
            size = [0.012] * 3
            size[u], size[v] = max(0.009, dx * 0.67), max(0.009, dy * 0.67)
            for side in sides:
                shade = ((0.59, 0.76), (0.5, 1.05), (0.67, 0.92))[normal][side]
                point = [0.0] * 3
                point[normal] = (low, high)[side][normal]
                for i in range(nx):
                    for j in range(ny):
                        point[u] = low[u] + dx * (i + 0.5)
                        point[v] = low[v] + dy * (j + 0.5)
                        self.splat(point, size, color, shade=shade)

    def pumpkin(self, x, y, z, radius):
        height = radius * 0.85
        for j in range(1, 25):
            polar = math.pi * j / 25
            for i in range(64):
                theta = math.tau * i / 64
                lobes = 0.94 + 0.06 * math.cos(10 * theta)
                ring = radius * lobes * math.sin(polar)
                px, py, pz = ring * math.cos(theta), height * math.cos(polar), ring * math.sin(theta)
                eye = abs(abs(px) - radius * 0.29) < max(0, radius * 0.19 - py * 0.28)
                mouth = abs(px) < radius * 0.48 and abs(py + radius * 0.16 + px**2 / radius * 0.38) < radius * 0.075
                cutout = pz > 0 and ((eye and 0.04 < py / radius < 0.34) or mouth)
                color = (255, 205, 80) if cutout else (233, 100, 31)
                shade = 1.0 if cutout else 0.81 + 0.14 * py / radius + 0.08 * math.cos(10 * theta)
                self.splat((x + px, y + height + py, z + pz), (radius * 0.073,) * 3, color, shade=shade)
        self.box((x - radius * .08, y + height * 1.97, z - radius * .09),
                 (x + radius * .08, y + height * 2.26, z + radius * .09), (104, 109, 58), .034)

    def window(self):
        """Put a recessed amber arch and its stone trim into the back wall."""
        for i in range(42):
            for j in range(53):
                x, y = -1.78 + i * 0.052, 0.9 + j * 0.052
                outer = inside_arch(x, y, -0.7, 1.03, 2.30, 0.96)
                if not outer:
                    continue
                inner = inside_arch(x, y, -0.7, 1.19, 2.30, 0.79)
                mullion = abs(x + 0.7) < 0.048 or abs(y - 2.10) < 0.052
                if inner and not mullion:
                    glow = math.exp(-2.0 * (x + 0.72)**2 - 2.4 * (y - 1.72)**2)
                    color = (165 + 90 * glow, 78 + 112 * glow, 45 + 57 * glow)
                else:
                    color = (66, 41, 53) if inner else (124, 77, 85)
                self.splat((x, y, -1.93 if inner else -1.88), (0.036, 0.036, 0.015), color)
        self.box((-1.76, 0.93, -2.05), (0.36, 1.08, -1.69), (140, 91, 94))

    def candle(self, x, y, z, height):
        self.box((x - .057, y, z - .057), (x + .057, y + height, z + .057), (227, 172, 123), .052)
        self.splat((x, y + height + .077, z), (.027, .069, .027), (255, 134, 46))
        self.splat((x, y + height + .055, z + .026), (.024, .038, .024), (255, 229, 158))

    def build(self):
        self.box((-2.95, -0.29, -2.35), (2.95, -0.08, 2.25), (86, 55, 86))
        self.box((-2.82, -0.09, -2.22), (2.82, 0.0, 2.12), (136, 90, 113))
        for row in range(9):
            for col in range(12):
                x, z = -2.78 + col * 0.465, -2.18 + row * 0.474
                k = self.random.randrange(-7, 8)
                color = (103 + k, 74 + k, 100 + k) if (row + col) % 2 else (127 + k, 89 + k, 110 + k)
                self.box((x, -0.023, z), (x + .434, .012, z + .442), color, .11)

        for row in range(10):
            y = 0.02 + row * 0.342
            for col in range(13):
                x = max(-2.78, -3.0 + col * .46 + (row % 2) * .23)
                edge = min(2.79, -3.0 + col * .46 + .432 + (row % 2) * .23)
                if edge > x:
                    k = self.random.randrange(-13, 13)
                    self.box((x, y, -2.22), (edge, y + .307, -1.99), (102 + k, 69 + k, 107 + k))
            for col in range(9 - row // 2):
                z = -2.18 + col * .456
                self.box((-2.8, y, z), (-2.58, y + .31, z + .428), (109, 75, 120))
        self.window()

        self.box((0.65, .02, -.55), (2.03, .23, .48), (112, 76, 94))
        self.box((.83, .23, -.41), (1.86, .58, .30), (127, 84, 101))
        self.pumpkin(1.34, .59, -.01, .52)
        self.pumpkin(.51, .025, 1.01, .38)
        self.pumpkin(1.68, .025, 1.30, .29)
        self.box((-2.28, .02, -.83), (-1.28, .33, .15), (114, 71, 69))
        self.box((-2.33, .33, -.88), (-1.24, .44, .2), (163, 95, 72))
        self.pumpkin(-1.81, .45, -.35, .28)
        for candle in [(-1.38, .45, -.18, .29), (-2.11, .45, -.09, .22), (.74, .23, .32, .28),
                       (1.85, .23, .39, .19), (-.84, .03, 1.35, .37), (-1.09, .03, 1.22, .22)]:
            self.candle(*candle)
        for _ in range(110):
            x = self.random.uniform(-2.7, 2.7)
            y = self.random.uniform(.25, 3.7)
            z = self.random.uniform(-1.79, 2.1)
            r = self.random.uniform(.009, .021)
            self.splat((x, y, z), (r,) * 3, (255, 160, 83), opacity=0.25)

    def write(self, path):
        with path.open("wb") as file:
            header = ["ply", "format binary_little_endian 1.0", f"element vertex {len(self.vertices)}"]
            header.extend(f"property float {name}" for name in PROPERTIES)
            file.write(("\n".join([*header, "end_header", ""])).encode("ascii"))
            vertex = struct.Struct(f"<{len(PROPERTIES)}f")
            for row in self.vertices:
                file.write(vertex.pack(*row))


def camera_path():
    # World in the PLY uses COLMAP's levelled frame. Rotate the camera about file-space
    # up (negative Y) and its own right axis, then invert the pose into camera-from-world.
    frames = []
    width, height, fov = 1200, 900, math.radians(49)
    focal = height / (2 * math.tan(fov / 2))
    for index in range(16):
        orbit = math.radians(30 - 70 * index / 15)
        eye_x, eye_y, eye_z = 8.05 * math.sin(orbit), 4.55, 8.05 * math.cos(orbit)
        target_y = 1.02
        tilt = math.atan2(eye_y - target_y, 8.05)
        cy, sy = math.cos(orbit), math.sin(orbit)
        cp, sp = math.cos(tilt), math.sin(tilt)
        right = (-cy, 0, -sy)
        down = (-sy * sp, cp, cy * sp)
        forward = (sy * cp, sp, -cy * cp)
        center = (-eye_x, -eye_y, eye_z)
        translation = [-sum(a * b for a, b in zip(axis, center)) for axis in (right, down, forward)]
        # R = Rx(tilt) · Ry(pi + orbit). Quaternion in COLMAP (w, x, y, z) order.
        a, b = math.cos(tilt / 2), math.sin(tilt / 2)
        c, d = math.cos(orbit / 2), math.sin(orbit / 2)
        frames.append({"quaternion_wxyz": [-a * d, -b * d, a * c, b * c], "translation": translation})
    return {"camera": {"width": width, "height": height, "fx": focal, "fy": focal,
                       "cx": width / 2, "cy": height / 2}, "levelled": True, "frames": frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    room = Room()
    room.build()
    room.write(output / "lantern-room.ply")
    (output / "lantern-room.json").write_text(json.dumps(camera_path()) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
