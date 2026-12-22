"""Simulates the foil pack of the /gacha clip: a sealed pouch with a card in it
that is torn open by pulling a strip off its right side.

The pouch is two flat sheets welded along the seals and blown up, so the
wrinkles by the seals are the ones real foil gets. Position based dynamics
(XPBD-style, small substeps) moves it: the sheets hardly stretch, resist
bending, keep the creases they are given, drag on the air, and slide over the
card. The strip is welded to the body along the tear line; a grip on its top
corner pulls it, and the welds let go as the tear runs down.

gacha-pack.py owns the choreography and passes it in as a Motion. This module
knows nothing about Blender beyond numpy, which Blender ships.
"""

from dataclasses import dataclass
from typing import Callable

import numpy as np

SUBSTEPS = 24
CELL = 0.042  # grid spacing in Blender units
GRAVITY = 9.0  # slower than life at this scale, so the eye can follow
FRONT, BACK = 0, 1


@dataclass
class Pouch:
    """The flat pouch: its size, its seals, the card in it, and the tear."""

    width: float
    height: float
    seal: float
    tear_x: Callable[[float], float]
    card_w: float
    card_h: float
    thickness: float  # of the filled pouch
    floor: float


@dataclass
class Motion:
    """What drives the pouch, each a function of the time in seconds."""

    pack: Callable[[float], np.ndarray]  # 4x4 world matrix of the held pack
    card: Callable[[float], np.ndarray]  # 4x4 world matrix of the card
    grip: Callable[[float], np.ndarray]  # where the strip's top corner is pulled to, in pack space
    front: Callable[[float], float]  # height the tear has reached
    tear_start: float
    tear_end: float
    let_go: float  # when nothing holds the pack any more
    end: float


class Sheet:
    """Two layers (front, back) of a grid of points: p[layer, row, column]."""

    def __init__(self, flat_x, flat_z):
        rows, cols = flat_x.shape
        self.rows, self.cols = rows, cols
        self.flat = np.stack([flat_x, np.zeros_like(flat_x), flat_z], axis=-1).astype(np.float32)
        self.p = np.repeat(self.flat[None], 2, axis=0).copy()
        self.p[FRONT, ..., 1] = -0.01
        self.p[BACK, ..., 1] = 0.01
        self.v = np.zeros_like(self.p)
        self.links = []
        # (row step, column step, stiffness, bends); a link joins a point to the
        # one that step away.
        for dj, di, stiffness, bends in ((0, 1, 1.0, False), (1, 0, 1.0, False), (1, 1, 0.55, False),
                                         (1, -1, 0.55, False), (0, 2, 0.12, True), (2, 0, 0.12, True)):
            self._add_links(dj, di, stiffness, bends)

    def _add_links(self, dj, di, stiffness, bends):
        """Splits one family of links in two halves that share no point, so
        each half can be solved in one array operation."""
        rows, cols = np.meshgrid(np.arange(self.rows), np.arange(self.cols), indexing="ij")
        inside = (rows + dj < self.rows) & (cols + di < self.cols) & (cols + di >= 0)
        rows, cols = rows[inside], cols[inside]
        # Walk along the step: alternate links go to alternate halves.
        parity = (cols // abs(di)) % 2 if di else (rows // dj) % 2
        for half in (0, 1):
            pick = parity == half
            if not pick.any():
                continue
            a = rows[pick] * self.cols + cols[pick]
            b = (rows[pick] + dj) * self.cols + cols[pick] + di
            flat = self.flat.reshape(-1, 3)
            rest = np.linalg.norm(flat[a] - flat[b], axis=1)
            self.links.append({"a": a, "b": b, "rest": np.stack([rest, rest]), "k": stiffness, "bends": bends})

    def solve_links(self):
        for layer in (FRONT, BACK):
            points = self.p[layer].reshape(-1, 3)
            for link in self.links:
                a, b = link["a"], link["b"]
                pa, pb = points[a], points[b]
                delta = pb - pa
                length = np.sqrt(np.einsum("ij,ij->i", delta, delta)) + 1e-9
                move = delta * (0.5 * link["k"] * (length - link["rest"][layer]) / length)[:, None]
                points[a] = pa + move
                points[b] = pb - move

    def set_creases(self, yield_ratio, rate):
        """Foil keeps a sharp fold: a bend past the yield point becomes, in
        part, the new resting shape."""
        for layer in (FRONT, BACK):
            points = self.p[layer].reshape(-1, 3)
            for link in self.links:
                if not link["bends"]:
                    continue
                length = np.linalg.norm(points[link["b"]] - points[link["a"]], axis=1)
                rest = link["rest"][layer]
                folded = length < rest * yield_ratio
                rest[folded] += (length[folded] - rest[folded]) * rate

    def normals(self):
        """Unit normals pointing out of the pouch."""
        dx, dz = np.empty_like(self.p), np.empty_like(self.p)
        dx[:, :, 1:-1] = self.p[:, :, 2:] - self.p[:, :, :-2]
        dx[:, :, 0], dx[:, :, -1] = self.p[:, :, 1] - self.p[:, :, 0], self.p[:, :, -1] - self.p[:, :, -2]
        dz[:, 1:-1] = self.p[:, 2:] - self.p[:, :-2]
        dz[:, 0], dz[:, -1] = self.p[:, 1] - self.p[:, 0], self.p[:, -1] - self.p[:, -2]
        n = np.cross(dx, dz)  # x cross z is -y: out of the front
        n[BACK] *= -1
        return n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-9)


def _weld(p, where):
    """Joins the two layers at the marked points."""
    middle = (p[FRONT][where] + p[BACK][where]) * 0.5
    p[FRONT][where] = middle
    p[BACK][where] = middle


def _keep_layers_apart(sheet, normals):
    """Stops the front from passing through the back."""
    p = sheet.p
    out = normals[FRONT] - normals[BACK]
    out /= np.linalg.norm(out, axis=-1, keepdims=True) + 1e-9
    gap = np.einsum("ijk,ijk->ij", p[FRONT] - p[BACK], out)
    push = np.where(gap < 0, -gap * 0.5, 0.0)[..., None] * out
    p[FRONT] += push
    p[BACK] -= push


def _slide_over_card(sheet, matrix, half_w, half_h, margin):
    """Pushes foil out of the card. The card lies back to front in the pack,
    so the pack's front layer is on the card's +Y side."""
    rotation, origin = matrix[:3, :3], matrix[:3, 3]
    local = (sheet.p - origin) @ rotation
    over = (np.abs(local[..., 0]) < half_w) & (np.abs(local[..., 2]) < half_h)
    for layer, side in ((FRONT, 1.0), (BACK, -1.0)):
        depth = margin - side * local[layer, ..., 1]
        # Only foil next to the card; a flap that swung round it is left alone.
        inside = over[layer] & (depth > 0) & (depth < 0.45)
        sheet.p[layer][inside] += (side * depth[inside])[:, None] * rotation[:, 1]


def simulate(pouch, motion, fps, frames, seed=5, log=lambda text: None):
    """Returns the point positions per frame, [frame, point, 3], and the grid
    layout as Mesh data."""
    rng = np.random.default_rng(seed)
    rows = round(pouch.height / CELL) + 1
    z = np.linspace(-pouch.height / 2, pouch.height / 2, rows)
    tear = np.array([pouch.tear_x(v) for v in z])
    left, right = -pouch.width / 2, pouch.width / 2

    def grid(x0, x1, cols):
        t = np.linspace(0, 1, cols)[None, :]
        return x0[:, None] * (1 - t) + x1[:, None] * t, np.repeat(z[:, None], cols, axis=1)

    body = Sheet(*grid(np.full(rows, left), tear, round((tear.mean() - left) / CELL) + 1))
    strip = Sheet(*grid(tear, np.full(rows, right), round((right - tear.mean()) / CELL) + 1))
    sheets = (body, strip)
    for sheet in sheets:
        sheet.p[..., 1] += rng.normal(0, 0.004, sheet.p.shape[:3])

    in_seal = np.abs(z) > pouch.height / 2 - pouch.seal
    sealed = []
    for sheet, edge in ((body, 0), (strip, -1)):
        where = np.repeat(in_seal[:, None], sheet.cols, axis=1)
        where[:, edge] = True
        if sheet is strip:
            where[:, -2:] = True
        else:
            where[:, :2] = True
        sealed.append(where)

    def join(attached):
        """Welds strip to body along the tear line where it still holds."""
        middle = (body.p[:, attached, -1] + strip.p[:, attached, 0]) * 0.5
        body.p[:, attached, -1] = middle
        strip.p[:, attached, 0] = middle

    dt = 1.0 / (fps * SUBSTEPS)
    still = np.eye(4)
    still[:3, :3] = np.diag([-1.0, -1.0, 1.0])
    everywhere = np.ones(rows, bool)

    # Blow the flat pouch up around the card and let the wrinkles settle.
    for step in range(900):
        push = 26.0 * min(1.0, step / 250)
        for sheet in sheets:
            n = sheet.normals()
            # The pressure eases off as the pouch fills to its thickness.
            room = 1 - np.abs(sheet.p[..., 1:2]) / (pouch.thickness / 2)
            sheet.v = (sheet.v + n * push * room * dt) * 0.985
            old = sheet.p.copy()
            sheet.p = (sheet.p + sheet.v * dt).astype(np.float32)
            sheet.old = old
        for sheet, where in zip(sheets, sealed):
            sheet.solve_links()
            _weld(sheet.p, where)
            _slide_over_card(sheet, still, pouch.card_w / 2 + 0.02, pouch.card_h / 2 + 0.02, 0.02)
        join(everywhere)
        for sheet in sheets:
            sheet.v = (sheet.p - sheet.old) / dt
    for sheet in sheets:
        sheet.shape = sheet.p.copy()
        sheet.v[:] = 0
        # What it settled into is what the foil now springs back to.
        points = sheet.p.reshape(2, -1, 3)
        for link in sheet.links:
            if link["bends"]:
                for layer in (FRONT, BACK):
                    link["rest"][layer] = np.linalg.norm(points[layer][link["b"]] - points[layer][link["a"]], axis=1)
    log(f"foil inflated, half thickness {np.abs(body.p[..., 1]).max():.3f}")

    # The hold: all over while sealed, then only the left side carries it.
    x01 = (body.flat[..., 0] - left) / pouch.width
    held_side = np.clip((0.36 - x01) / 0.24, 0, 1)
    held_side = held_side * held_side * (3 - 2 * held_side)

    mouth = np.clip((x01 - 0.55) / 0.35, 0, 1) * np.where(in_seal, 0.35, 1.0)[:, None]

    first = motion.pack(0.0)
    for sheet in sheets:
        sheet.p = (sheet.shape @ first[:3, :3].T + first[:3, 3]).astype(np.float32)
    out = [np.concatenate([_offset(sheet) for sheet in sheets])]

    grip_rows = z > pouch.height / 2 - 0.22
    for frame in range(1, frames):
        s0 = (frame - 1) / fps
        if s0 > motion.end:
            out.append(out[-1])
            continue
        for sub in range(SUBSTEPS):
            s = s0 + (sub + 1) * dt
            pack, card = motion.pack(s), motion.card(s)
            attached = z < motion.front(s)
            tearing = s >= motion.tear_start
            opened = min(1.0, max(0.0, (s - motion.tear_start) / (motion.tear_end - motion.tear_start)))
            loose = min(1.0, max(0.0, (s - motion.let_go) / 0.12))
            for sheet in sheets:
                if sub % 3 == 0:
                    sheet.n = sheet.normals()
                # Thin foil falls slowly: air resists it broadside on.
                broadside = np.einsum("...k,...k->...", sheet.v, sheet.n)[..., None] * sheet.n
                sheet.v -= broadside * min(1.0, 5.0 * dt) + sheet.v * (0.5 * dt)
                sheet.v[..., 2] -= GRAVITY * dt
                sheet.old = sheet.p
                sheet.p = (sheet.p + sheet.v * dt).astype(np.float32)

            # Torn foil springs open: the mouth gapes until the card is out.
            gape = body.n * (mouth * np.where(attached, 0.0, 1.0)[:, None] * (1 - loose) * 140.0 * dt * dt)[None, ..., None]
            body.p += gape.astype(np.float32)

            goal = body.shape @ pack[:3, :3].T + pack[:3, 3]
            weight = (0.10 * (1 - opened) + 0.10 * held_side * opened) * (1 - loose) + 0.004 * (1 - opened)
            weight = weight * np.where(attached[:, None], 1.0, 1 - 0.97 * mouth)
            body.p += ((goal - body.p) * weight[..., None]).astype(np.float32)
            if s < motion.tear_end + 0.02:
                goal = strip.shape @ pack[:3, :3].T + pack[:3, 3]
                hold = np.where(attached, 0.10 * (1 - opened), 0.0)
                strip.p += ((goal - strip.p) * hold[None, :, None, None]).astype(np.float32)
            if tearing and s < motion.tear_end + 0.03:
                target = pack[:3, :3] @ motion.grip(s) + pack[:3, 3]
                held = strip.p[:, grip_rows]
                strip.p[:, grip_rows] = held + ((target - held.mean(axis=(0, 1, 2))) * 0.25).astype(np.float32)

            for _ in range(2):
                for sheet in sheets:
                    sheet.solve_links()
                join(attached)
            for sheet, where in zip(sheets, sealed):
                _weld(sheet.p, where)
                _keep_layers_apart(sheet, sheet.n)
                if s < motion.let_go + 0.1:
                    _slide_over_card(sheet, card, pouch.card_w / 2 + 0.02, pouch.card_h / 2 + 0.02, 0.022)
                below = sheet.p[..., 2] < pouch.floor + 0.01
                sheet.p[..., 2][below] = pouch.floor + 0.01
                sheet.v = (sheet.p - sheet.old) / dt
                sheet.v[below] *= 0.9
                speed = np.linalg.norm(sheet.v, axis=-1, keepdims=True)
                sheet.v *= np.minimum(1.0, 30.0 / (speed + 1e-6))
        strip.set_creases(0.95, 0.10)
        body.set_creases(0.90, 0.05)
        out.append(np.concatenate([_offset(sheet) for sheet in sheets]))
        if frame % 15 == 0:
            log(f"foil frame {frame}")
    return np.stack(out).astype(np.float32), _layout(sheets, tear)


def _offset(sheet):
    """The points as drawn: the layers a hair apart, so welded foil has an
    outside on both sides."""
    return (sheet.p + sheet.normals() * 0.005).reshape(-1, 3)


def _layout(sheets, tear):
    """Faces, flat coordinates, and each point's distance from the tear line
    and layer, in the order simulate stacks the points."""
    faces, flat, edge, layers = [], [], [], []
    base = 0
    for sheet in sheets:
        for layer in (FRONT, BACK):
            j, i = np.meshgrid(np.arange(sheet.rows - 1), np.arange(sheet.cols - 1), indexing="ij")
            a = (base + j * sheet.cols + i).ravel()
            quads = np.stack([a, a + 1, a + sheet.cols + 1, a + sheet.cols], axis=1)
            faces.append(quads if layer == FRONT else quads[:, ::-1])
            flat.append(sheet.flat[..., [0, 2]].reshape(-1, 2))
            edge.append(np.abs(sheet.flat[..., 0] - tear[:, None]).ravel())
            layers.append(np.full(sheet.rows * sheet.cols, float(layer)))
            base += sheet.rows * sheet.cols
    return {"faces": np.concatenate(faces), "flat": np.concatenate(flat),
            "edge": np.concatenate(edge), "layer": np.concatenate(layers)}


def write_pc2(path, points, first_frame):
    """Writes a point cache Blender's Mesh Cache modifier can play, which gives
    Cycles the in-between positions it needs for motion blur."""
    count, size = points.shape[:2]
    with open(path, "wb") as handle:
        handle.write(b"POINTCACHE2\0")
        np.array([1, size], "<i4").tofile(handle)
        np.array([first_frame, 1.0], "<f4").tofile(handle)
        np.array([count], "<i4").tofile(handle)
        points.astype("<f4").tofile(handle)
