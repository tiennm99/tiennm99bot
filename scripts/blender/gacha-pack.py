"""Builds and renders the pre-rendered clips of the /gacha card-pack wish.

One clip per rarity. A printed foil pack floats in a dark, hazy room and turns
once. It trembles, then a strip is pulled off its right side from top to
bottom in two tugs. The foil is simulated (foil_sim.py), so it creases, curls
and gapes as it tears. The card inside shines, and the scene is path traced,
so the light gets out only where the foil has torn. The pack is dragged off
the card to the left; the card leaps toward the camera, spinning past a light
behind it, and stops face up in its beams. Its holographic face carries the
rank letter and the stars; the bot's cardpack package draws the label onto the
card and adds the landing flash on top.

Besides the frames, the script writes track.json: for every frame, where the
card's label area lands on screen, how squarely the face points at the camera,
how far the shine sweep has crossed the card, and how visible the label is.
Go warps the label with it, so the label sticks to the card as it moves.

Run it through `scripts/gen-assets.sh gacha`, which renders each rarity and
encodes the frames into internal/modules/random/cardpack/assets/. On its own
(Blender 5 or newer, Cycles):

    blender -b --factory-startup -P scripts/blender/gacha-pack.py -- \\
        --rarity 5 --out <frames-dir> [--frames 1,60,120] [--percent 50]

Frames land in <frames-dir>/frame-0001.png and up, the track beside them.
"""

import argparse
import json
import math
import os
import random
import sys

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import foil_sim  # noqa: E402  (beside this file, which Blender does not put on the path)

FPS = 30
# Must match Width, Height, FPS and DurationSeconds in
# internal/modules/random/cardpack/cardpack.go.
WIDTH, HEIGHT = 540, 960
TOTAL_SECONDS = 7.0

# Seconds from the start of the clip. The bot's flash and star glows use
# LAND, STARS_START and STAR_STEP too (cardpack.go); change them together.
# The closed pack turns once, trembles, and is torn down its right side in
# two tugs; the strip snaps off at TEAR. The card stays upright while the
# pack slides off it to the left, turning as it goes and dropping away down
# left; then the card spins 3.5 turns to land face on.
PACK_TURN = (0.2, 0.35, 1.2, 1.42)  # wind back, turn, settle, settled
TREMBLE_START = 1.35
TUGS = ((1.55, 1.74, 0.3), (1.80, 2.10, 1.0))  # start, end, fraction torn by the end
TEAR = 2.10
# The pack turns up to PACK_ROLL counter-clockwise as it slides, starting
# once the card is ROLL_FROM out, so it leaves the way a torn wrapper is tossed
# aside.
PACK_ROLL = math.radians(50)
ROLL_FROM, ROLL_TO = 1.2, 4.5
SLIDE_START, SLIDE_TIME = 2.30, 0.70
CARD_CLEAR = 2.73
PACK_GONE = 3.6  # the empty pack and the strip are out of shot
SPIN_START, LAND = 2.78, 4.0
LABEL_IN = (3.72, 4.10)
STARS_START, STAR_STEP = 4.30, 0.14
SWEEPS = ((4.85, 5.55), (6.15, 6.8))

# Card size in Blender units; its face looks toward -Y when unrotated.
# Thin as a playing card. cardpack.go repeats CARD_W, CARD_H, CARD_RADIUS and
# STARS_Z to keep its light behind the card and on the stars.
CARD_W, CARD_H, CARD_T = 2.4, 3.36, 0.01
CARD_RADIUS = 0.15
# The label area on the face, in card units from its centre. Go fits the
# label inside it.
LABEL_BOX = (-1.0, -0.62, 1.0, -0.06)  # left, bottom, right, top
RANK_Z = 0.62
STARS_Z = -0.98

# Pack size, sealed flat; foil_sim fills it and tears it.
PACK_W, PACK_H = 3.0, 4.5
SEAL = 0.3
PACK_Y = 1.0

PACK_THICKNESS = 0.5
FLOOR_Z = -3.05
# Slower than life at this size, so the eye can follow; foil_sim has the same.
GRAVITY = foil_sim.GRAVITY

CAMERA_START = Vector((0, -10.4, 0.15))
CAMERA_HOLD = Vector((0, -9.4, 0.05))
CARD_REST = Vector((0, -0.6, 0.12))

PALETTES = {
    3: {"glow": (0.25, 0.55, 1.0), "shaft": (0.2, 0.5, 1.0), "core": (0.85, 0.93, 1.0), "deep": (0.008, 0.02, 0.07), "tint": (0.03, 0.12, 0.42),
        "metal": (0.72, 0.8, 0.95), "rank": "B"},
    4: {"glow": (0.62, 0.3, 1.0), "shaft": (0.6, 0.25, 1.0), "core": (0.95, 0.86, 1.0), "deep": (0.03, 0.008, 0.07), "tint": (0.2, 0.05, 0.45),
        "metal": (0.85, 0.7, 1.0), "rank": "A"},
    5: {"glow": (1.0, 0.6, 0.14), "shaft": (1.0, 0.46, 0.12), "core": (1.0, 0.95, 0.8), "deep": (0.05, 0.025, 0.006), "tint": (0.42, 0.18, 0.02),
        "metal": (1.0, 0.76, 0.33), "rank": "S"},
}

# How loud each rarity is; every beat exists at every rarity. core is the light
# the card gives off in the pack, back the light behind it once it lands.
TIERS = {
    3: {"scraps": 26, "burst": 60, "embers": 14, "core": 110, "back": 0.5, "streaks": False, "holo": 0.55},
    4: {"scraps": 34, "burst": 110, "embers": 24, "core": 160, "back": 0.75, "streaks": True, "holo": 0.8},
    5: {"scraps": 44, "burst": 190, "embers": 40, "core": 220, "back": 1.0, "streaks": True, "holo": 1.0},
}

# Lights and reflections that take the rarity colour stay this pale blue while
# the pack is closed, so nothing gives the rarity away before the tear.
NEUTRAL = (0.8, 0.85, 1.0)

PREFIX = "Gacha"
SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"


def frame_at(seconds):
    """Blender frame number (1-based) shown at `seconds` into the clip."""
    return 1 + round(seconds * FPS)


def seconds_at(frame):
    return (frame - 1) / FPS


LAST_FRAME = frame_at(TOTAL_SECONDS) - 1


def clamp01(value):
    return min(1.0, max(0.0, value))


def progress(seconds, start, end):
    return clamp01((seconds - start) / (end - start))


def smooth(t):
    return t * t * (3 - 2 * t)


def ease_out_cubic(t):
    return 1 - (1 - t) ** 3


def ease_out_quart(t):
    return 1 - (1 - t) ** 4


def torn_fraction(s):
    """How far down the right side the tear has run: the first tug starts
    slowly through the top seal, the second accelerates and snaps the bottom."""
    done = 0.0
    for start, end, reach in TUGS:
        p = progress(s, start, end)
        if p <= 0:
            break
        done = lerp(done, reach, smooth(p) if reach < 1 else p ** 1.6)
    return done


def lerp(a, b, t):
    return a + (b - a) * t


def hidden_glow(palette, s):
    """The rarity glow colour, kept neutral until the first tug and blended in
    as the pack tears."""
    t = smooth(progress(s, TUGS[0][0], TEAR))
    return tuple(lerp(a, b, t) for a, b in zip(NEUTRAL, palette["glow"]))


# --- scene plumbing -------------------------------------------------------


def reset():
    for scene in [s for s in bpy.data.scenes if s.name.startswith(PREFIX)]:
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.scenes.remove(scene)
    for collection in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras,
                       bpy.data.curves, bpy.data.worlds, bpy.data.node_groups):
        for block in [b for b in collection if b.name.startswith(PREFIX) and b.users == 0]:
            collection.remove(block)


def new_scene():
    scene = bpy.data.scenes.new(f"{PREFIX}Scene")
    # Path traced, so the light in the pack gets out only through the tear and
    # lands on the foil, the card and the floor by itself.
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = WIDTH
    scene.render.resolution_y = HEIGHT
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_persistent_data = True
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.5
    # Centred, so the blur straddles the instant the bot's track samples.
    scene.render.motion_blur_position = "CENTER"
    scene.frame_start = 1
    scene.frame_end = LAST_FRAME
    cycles = scene.cycles
    cycles.samples = 32
    cycles.use_adaptive_sampling = True
    cycles.adaptive_threshold = 0.06
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.max_bounces = 7
    cycles.glossy_bounces = 5
    cycles.diffuse_bounces = 3
    cycles.transparent_max_bounces = 12
    cycles.caustics_reflective = False
    cycles.caustics_refractive = False
    cycles.blur_glossy = 0.6
    cycles.sample_clamp_indirect = 6.0
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Punchy"
    return scene


def use_device(scene, device):
    """Render on the GPU unless told not to, which leaves the CPU free."""
    if device == "cpu":
        print("rendering on the CPU")
        return
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = backend
        except TypeError:
            continue  # not in this build of Blender
        prefs.refresh_devices()
        gpus = [d for d in prefs.devices if d.type == backend]
        if not gpus:
            continue
        for d in prefs.devices:
            d.use = d.type == backend
        scene.cycles.device = "GPU"
        # Denoising on the GPU hangs a Radeon 780M until the driver resets it.
        scene.cycles.denoising_use_gpu = False
        print(f"rendering on the GPU: {', '.join(d.name for d in gpus)} ({backend})")
        return
    if device == "gpu":
        sys.exit("no GPU that Cycles can use; an AMD card needs the HIP runtime installed")
    print("WARNING: no GPU that Cycles can use, rendering on the CPU", file=sys.stderr)


def link(scene, obj):
    scene.collection.objects.link(obj)
    return obj


def node_material(name):
    material = bpy.data.materials.new(f"{PREFIX}{name}")
    if material.node_tree is None:
        material.use_nodes = True
    material.node_tree.nodes.clear()
    return material, material.node_tree.nodes, material.node_tree.links


def math_node(nodes, links, operation, a=None, b=None, clamp=False):
    """Math node fed by sockets or constants."""
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    node.use_clamp = clamp
    for index, value in enumerate((a, b)):
        if value is None:
            continue
        if isinstance(value, (int, float)):
            node.inputs[index].default_value = value
        else:
            links.new(value, node.inputs[index])
    return node.outputs[0]


def map_range(nodes, links, value, from_min, from_max, to_min=0.0, to_max=1.0, smooth_step=True):
    node = nodes.new("ShaderNodeMapRange")
    node.interpolation_type = "SMOOTHSTEP" if smooth_step else "LINEAR"
    links.new(value, node.inputs["Value"])
    node.inputs["From Min"].default_value = from_min
    node.inputs["From Max"].default_value = from_max
    node.inputs["To Min"].default_value = to_min
    node.inputs["To Max"].default_value = to_max
    return node.outputs["Result"]


def mix_rgb(nodes, links, factor, a, b, blend="MIX"):
    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = blend
    sockets = {s.identifier: s for s in mix.inputs}
    for socket, value in ((sockets["Factor_Float"], factor), (sockets["A_Color"], a), (sockets["B_Color"], b)):
        if isinstance(value, (int, float)):
            socket.default_value = value
        elif isinstance(value, tuple):
            socket.default_value = (*value[:3], 1)
        else:
            links.new(value, socket)
    return next(o for o in mix.outputs if o.identifier == "Result_Color")


def glow_material(name, color, strength, falloff=0.0):
    """Additive emission that never occludes. With falloff, the glow fades
    toward the silhouette, so round meshes read as soft balls of light."""
    material, nodes, links = node_material(name)
    output = nodes.new("ShaderNodeOutputMaterial")
    add = nodes.new("ShaderNodeAddShader")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = (*color, 1)
    scale = nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.name = "Strength"
    scale.inputs[0].default_value = 1.0
    scale.inputs[1].default_value = strength
    if falloff > 0:
        weight = nodes.new("ShaderNodeLayerWeight")
        weight.inputs["Blend"].default_value = 0.5
        facing = math_node(nodes, links, "SUBTRACT", 1.0, weight.outputs["Facing"])
        links.new(math_node(nodes, links, "POWER", facing, falloff), scale.inputs[0])
    links.new(scale.outputs[0], emission.inputs["Strength"])
    links.new(transparent.outputs[0], add.inputs[0])
    links.new(emission.outputs[0], add.inputs[1])
    links.new(add.outputs[0], output.inputs["Surface"])
    return material


def strength_socket(material):
    return material.node_tree.nodes["Strength"].inputs[1]


def metal_material(name, color, roughness=0.22, emission=None, emission_strength=0.0):
    material, nodes, links = node_material(name)
    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Metallic"].default_value = 1.0
    bsdf.inputs["Roughness"].default_value = roughness
    if emission:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    # Fine brushed grain, so highlights break up like real metal leaf.
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 60
    noise.inputs["Detail"].default_value = 4
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    links.new(bsdf.outputs[0], output.inputs["Surface"])
    return material


def key_value(socket, frame, value):
    socket.default_value = value
    socket.keyframe_insert("default_value", frame=frame)


def no_shadow(obj):
    obj.visible_shadow = False
    return obj


def make_mesh(name, verts, faces):
    mesh = bpy.data.meshes.new(f"{PREFIX}{name}")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    return bpy.data.objects.new(f"{PREFIX}{name}", mesh)


def uv_sphere(name, radius, segments=16, rings=8):
    bm_verts = [(0, 0, radius)]
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        for seg in range(segments):
            theta = 2 * math.pi * seg / segments
            bm_verts.append((radius * math.sin(phi) * math.cos(theta), radius * math.sin(phi) * math.sin(theta),
                             radius * math.cos(phi)))
    bm_verts.append((0, 0, -radius))
    faces = [(0, 1 + (s + 1) % segments, 1 + s) for s in range(segments)]
    for ring in range(rings - 2):
        a, b = 1 + ring * segments, 1 + (ring + 1) * segments
        faces += [(a + s, a + (s + 1) % segments, b + (s + 1) % segments, b + s) for s in range(segments)]
    last = len(bm_verts) - 1
    base = 1 + (rings - 2) * segments
    faces += [(base + s, base + (s + 1) % segments, last) for s in range(segments)]
    obj = make_mesh(name, bm_verts, faces)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def flat_quad(name, width, height):
    """Quad in the XZ plane, facing -Y, centred on the origin, with UVs."""
    w, h = width / 2, height / 2
    obj = make_mesh(name, [(-w, 0, -h), (w, 0, -h), (w, 0, h), (-w, 0, h)], [(0, 1, 2, 3)])
    uv = obj.data.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = coord
    return obj


def star_outline(points, outer, inner, phase=math.pi / 2):
    out = []
    for i in range(points * 2):
        radius = outer if i % 2 == 0 else inner
        angle = phase + math.pi * i / points
        out.append((radius * math.cos(angle), radius * math.sin(angle)))
    return out


def extrude_outline(name, outline, depth, axis="Y"):
    """Prism from a convex-ish 2D outline (x, up) drawn on the XZ plane, front
    face toward -Y, depth along +Y. Star outlines use a centre fan, so they
    stay correct even though they are not convex."""
    n = len(outline)
    verts = [(x, 0, z) for x, z in outline] + [(x, depth, z) for x, z in outline]
    verts += [(0, 0, 0), (0, depth, 0)]
    front_c, back_c = 2 * n, 2 * n + 1
    faces = [(i, (i + 1) % n, front_c) for i in range(n)]
    faces += [(n + (i + 1) % n, n + i, back_c) for i in range(n)]
    faces += [(i, n + i, n + (i + 1) % n, (i + 1) % n) for i in range(n)]
    obj = make_mesh(name, verts, faces)
    bevel = obj.modifiers.new("Bevel", "BEVEL")
    bevel.width = min(0.012, depth * 0.45)
    bevel.segments = 2
    bevel.limit_method = "ANGLE"
    return obj


def annulus(name, inner, outer, depth, segments=96):
    """Flat ring on the XZ plane, front face toward -Y, extruded by depth
    along +Y (negative depth extrudes toward -Y, for the card back)."""
    ring = [(math.cos(2 * math.pi * k / segments), math.sin(2 * math.pi * k / segments)) for k in range(segments)]
    verts = []
    for y in (0, depth):
        verts += [(x * outer, y, z * outer) for x, z in ring] + [(x * inner, y, z * inner) for x, z in ring]
    n = segments
    faces = []
    for k in range(n):
        a, b = k, (k + 1) % n
        front = (a, b, n + b, n + a)
        back = (2 * n + a, 2 * n + n + a, 2 * n + n + b, 2 * n + b)
        faces += [front, back]
        faces.append((2 * n + a, 2 * n + b, b, a))  # outer wall
        faces.append((n + a, n + b, 3 * n + b, 3 * n + a))  # inner wall
    if depth < 0:
        faces = [tuple(reversed(f)) for f in faces]
    obj = make_mesh(name, verts, faces)
    bevel = obj.modifiers.new("Bevel", "BEVEL")
    bevel.width = min(0.006, abs(depth) * 0.4)
    bevel.segments = 2
    bevel.limit_method = "ANGLE"
    return obj


def flat_shape(name, loops, depth, material):
    """A flat filled shape from closed polylines (x, up); an inner loop cuts a
    hole. Facing -Y like text, depth thick, with a hint of bevel."""
    curve = bpy.data.curves.new(f"{PREFIX}{name}", "CURVE")
    curve.dimensions = "2D"
    curve.fill_mode = "BOTH"
    curve.extrude = depth / 2
    curve.bevel_depth = min(0.003, depth / 2)
    curve.bevel_resolution = 1
    for loop in loops:
        spline = curve.splines.new("POLY")
        spline.points.add(len(loop) - 1)
        for point, (x, z) in zip(spline.points, loop):
            point.co = (x, z, 0, 1)
        spline.use_cyclic_u = True
    curve.materials.append(material)
    obj = bpy.data.objects.new(f"{PREFIX}{name}", curve)
    obj.rotation_euler = (math.pi / 2, 0, 0)
    return obj


def offset_path(path, width):
    """Left and right edges of a stroke of the given half width along path."""
    left, right = [], []
    for i, (x, z) in enumerate(path):
        ax, az = path[max(0, i - 1)]
        bx, bz = path[min(len(path) - 1, i + 1)]
        dx, dz = bx - ax, bz - az
        length = math.hypot(dx, dz) or 1.0
        nx, nz = -dz / length, dx / length
        w = width * (1 - 0.55 * i / (len(path) - 1))  # tapering to the tip
        left.append((x + nx * w, z + nz * w))
        right.append((x - nx * w, z - nz * w))
    return left, right


def cat_outline():
    """A cat seen from behind, sitting: a pear-shaped body, a round head with
    two ears, and a small tail hanging down and curling. Feet at the origin,
    about 0.7 tall, the tail reaching below."""
    side = [(0.10, 0.0), (0.165, 0.025), (0.19, 0.09), (0.185, 0.18), (0.155, 0.27), (0.11, 0.35),
            (0.085, 0.41), (0.11, 0.455), (0.125, 0.51), (0.12, 0.565), (0.125, 0.665), (0.06, 0.61)]
    right = side
    left = [(-x, z) for x, z in reversed(side)]
    tail = [(0.07, 0.01), (0.085, -0.07), (0.085, -0.15), (0.065, -0.22), (0.02, -0.26), (-0.03, -0.255), (-0.055, -0.22)]
    outer, inner = offset_path(tail, 0.022)
    # Up the right side, over the head, down the left, then out along the
    # tail's left edge and back along its right edge.
    return right + left + [(-0.10, 0.0), (0.03, 0.0)] + inner + list(reversed(outer))


def moon_cat_emblem(size):
    """The pack's emblem: a plain crescent moon opening to the right with a
    cat sitting on its lower horn, inside a diamond frame. Returns
    (name, loops) pieces, size being the moon radius."""
    # Crescent: the outer circle minus an offset inner circle.
    cx, cz, r = 0.2, 0.08, 0.92

    def outside_inner(a):
        x, z = math.cos(a), math.sin(a)
        return (x - cx) ** 2 + (z - cz) ** 2 > r * r

    steps = 720
    angles = [2 * math.pi * k / steps for k in range(steps)]
    start = next(k for k in range(steps) if outside_inner(angles[k]) and not outside_inner(angles[k - 1]))
    outer = []
    k = start
    while outside_inner(angles[k % steps]):
        outer.append((math.cos(angles[k % steps]), math.sin(angles[k % steps])))
        k += 1
    a0 = math.atan2(outer[-1][1] - cz, outer[-1][0] - cx)
    a1 = math.atan2(outer[0][1] - cz, outer[0][0] - cx)
    if a1 > a0:
        a1 -= 2 * math.pi
    inner = [(cx + r * math.cos(lerp(a0, a1, t / 60)), cz + r * math.sin(lerp(a0, a1, t / 60))) for t in range(1, 60)]
    moon = [(x * size, z * size) for x, z in outer + inner]
    # The cat sits on the lower horn, on the inner curve.
    seat_x = 0.5
    seat_z = cz - math.sqrt(r * r - (seat_x - cx) ** 2)
    cat = [((seat_x + x * 1.05) * size, (seat_z - 0.01 + z * 1.05) * size) for x, z in cat_outline()]
    d_out, d_in = size * 1.55, size * 1.47
    diamond = [[(0, d), (d, 0), (0, -d), (-d, 0)] for d in (d_out, d_in)]
    return [("Moon", [moon]), ("Cat", [cat]), ("Diamond", diamond)]


def text_object(name, body, size, depth, material):
    curve = bpy.data.curves.new(f"{PREFIX}{name}", "FONT")
    curve.body = body
    if os.path.exists(SERIF):
        curve.font = bpy.data.fonts.load(SERIF, check_existing=True)
    curve.size = size
    curve.extrude = depth
    curve.bevel_depth = depth * 0.5
    curve.bevel_resolution = 3
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.materials.append(material)
    obj = bpy.data.objects.new(f"{PREFIX}{name}", curve)
    # Text lies in XY; stand it up so it reads from -Y.
    obj.rotation_euler = (math.pi / 2, 0, 0)
    return obj


def bake(obj, frames, fn):
    """Keys location, rotation and scale every frame from fn(seconds), which
    returns (location, rotation euler, scale) with None for unchanged parts."""
    for frame in frames:
        location, rotation, scale = fn(seconds_at(frame))
        if location is not None:
            obj.location = location
            obj.keyframe_insert("location", frame=frame)
        if rotation is not None:
            obj.rotation_euler = rotation
            obj.keyframe_insert("rotation_euler", frame=frame)
        if scale is not None:
            obj.scale = scale if isinstance(scale, (tuple, Vector)) else (scale, scale, scale)
            obj.keyframe_insert("scale", frame=frame)
    set_linear(obj)


def bake_matrix(obj, frames, fn):
    """Keys location and rotation every frame from fn(seconds), a world (or
    parent-space) matrix. Each Euler is chosen closest to the last, so a
    whole turn never flips inside the motion blur shutter."""
    previous = None
    for frame in frames:
        location, rotation, _ = fn(seconds_at(frame)).decompose()
        euler = rotation.to_euler("XYZ", previous) if previous is not None else rotation.to_euler("XYZ")
        previous = euler
        obj.location = location
        obj.rotation_euler = euler
        obj.keyframe_insert("location", frame=frame)
        obj.keyframe_insert("rotation_euler", frame=frame)
    set_linear(obj)


def set_linear(obj):
    action = obj.animation_data.action if obj.animation_data else None
    if action is None:
        return
    # Blender 4.4+ keeps F-curves in layered channelbags.
    curves = []
    if hasattr(action, "layers") and action.layers:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    curves.extend(bag.fcurves)
    else:
        curves = list(action.fcurves)
    for curve in curves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"


ALL_FRAMES = range(1, LAST_FRAME + 1)


def frames_between(start, end):
    return range(max(1, frame_at(start) - 1), min(LAST_FRAME, frame_at(end) + 1) + 1)


# --- the card -------------------------------------------------------------


def rounded_rect(width, height, radius, segments=8):
    w, h = width / 2 - radius, height / 2 - radius
    points = []
    for corner, (cx, cz) in enumerate(((w, -h), (w, h), (-w, h), (-w, -h))):
        start = -math.pi / 2 + corner * math.pi / 2
        for s in range(segments + 1):
            angle = start + (math.pi / 2) * s / segments
            points.append((cx + radius * math.cos(angle), cz + radius * math.sin(angle)))
    return points


def card_mesh():
    """Rounded slab: material 0 the face (-Y), 1 the back (+Y), 2 the edge.
    Cut into columns, so it can flex about its upright axis."""
    outline = rounded_rect(CARD_W, CARD_H, CARD_RADIUS)
    xs = sorted({round(x, 5) for x, _ in outline} | {round(CARD_W * (k / 24 - 0.5), 5) for k in range(1, 24)})
    half = CARD_W / 2 - CARD_RADIUS

    def top(x):
        over = max(0.0, abs(x) - half)
        return CARD_H / 2 - CARD_RADIUS + math.sqrt(max(0.0, CARD_RADIUS ** 2 - over ** 2))

    t = CARD_T / 2
    n = len(xs)
    verts = [(x, y, z) for y in (-t, t) for sign in (-1, 1) for x in xs for z in (sign * top(x),)]
    low, high, back_low, back_high = 0, n, 2 * n, 3 * n
    faces, slots = [], []
    for k in range(n - 1):
        faces += [(low + k, low + k + 1, high + k + 1, high + k),
                  (back_low + k + 1, back_low + k, back_high + k, back_high + k + 1),
                  (low + k + 1, low + k, back_low + k, back_low + k + 1),
                  (high + k, high + k + 1, back_high + k + 1, back_high + k)]
        slots += [0, 1, 2, 2]
    last = n - 1
    faces += [(low, high, back_high, back_low), (low + last, back_low + last, back_high + last, high + last)]
    slots += [2, 2]
    obj = make_mesh("Card", verts, faces)
    mesh = obj.data
    uv = mesh.uv_layers.new(name="UVMap")
    for polygon, slot in zip(mesh.polygons, slots):
        polygon.material_index = slot
        for loop_index in polygon.loop_indices:
            x, _, z = mesh.vertices[mesh.loops[loop_index].vertex_index].co
            u = (x + CARD_W / 2) / CARD_W
            if slot == 1:
                u = 1 - u  # the back reads correctly from behind
            uv.data[loop_index].uv = (u, (z + CARD_H / 2) / CARD_H)
    return obj


def flex_card(scene, card):
    """Bends the card and all that is on it with one lattice: a card has some
    give as it is pulled, whipped round and stopped."""
    data = bpy.data.lattices.new(f"{PREFIX}Flex")
    data.points_u, data.points_v, data.points_w = 9, 2, 2
    lattice = link(scene, bpy.data.objects.new(f"{PREFIX}Flex", data))
    lattice.scale = (CARD_W * 1.02, 0.8, CARD_H * 1.02)
    lattice.parent = card
    lattice.shape_key_add(name="Basis")
    bent = lattice.shape_key_add(name="Bend")
    for point in bent.data:
        point.co.y += ((2 * point.co.x) ** 2 - 0.33) / 0.8
    for obj in [card] + [o for o in card.children_recursive if o.type in {"MESH", "FONT", "CURVE"}]:
        obj.modifiers.new("Flex", "LATTICE").object = lattice
    bent.slider_min, bent.slider_max = -1, 1
    for frame in ALL_FRAMES:
        bent.value = card_bend(seconds_at(frame))
        bent.keyframe_insert("value", frame=frame)


def card_frame_mask(nodes, links, uv_sep, bands):
    """Mask of thin lines running parallel to the card's rounded edge, at the
    given insets (in card units)."""
    u, v = uv_sep.outputs["X"], uv_sep.outputs["Y"]
    du = math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "MINIMUM", u, math_node(nodes, links, "SUBTRACT", 1.0, u)), CARD_W)
    dv = math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "MINIMUM", v, math_node(nodes, links, "SUBTRACT", 1.0, v)), CARD_H)
    # Rounded distance near the corners: length of the inset vector.
    r = 0.28
    cu = math_node(nodes, links, "MAXIMUM", math_node(nodes, links, "SUBTRACT", r, du), 0.0)
    cv = math_node(nodes, links, "MAXIMUM", math_node(nodes, links, "SUBTRACT", r, dv), 0.0)
    corner = math_node(nodes, links, "SQRT", math_node(nodes, links, "ADD",
                       math_node(nodes, links, "MULTIPLY", cu, cu), math_node(nodes, links, "MULTIPLY", cv, cv)))
    edge = math_node(nodes, links, "MINIMUM", du, dv)
    inset = math_node(nodes, links, "SUBTRACT", r, corner)
    # Near a corner the distance is to the rounded corner, else to the edge.
    near_corner = math_node(nodes, links, "LESS_THAN", edge, r)
    distance = math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", near_corner, math_node(nodes, links, "MAXIMUM", inset, 0.0)),
                         math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "SUBTRACT", 1.0, near_corner), edge))
    total = None
    for center, half in bands:
        offset = math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", distance, center))
        line = map_range(nodes, links, offset, half, half * 0.4)
        total = line if total is None else math_node(nodes, links, "MAXIMUM", total, line)
    return total


def face_material(rarity, palette, tier):
    """Glassy holographic face: a deep gradient, iridescent contour lines that
    shift with the viewing angle, a metal frame, and a keyed shine sweep."""
    material, nodes, links = node_material(f"Face{rarity}")
    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    coords = nodes.new("ShaderNodeTexCoord")
    uv_sep = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coords.outputs["UV"], uv_sep.inputs[0])
    u, v = uv_sep.outputs["X"], uv_sep.outputs["Y"]

    # Deep gradient: a glow of the rarity tint low on the card, near black above.
    low = math_node(nodes, links, "POWER", math_node(nodes, links, "SUBTRACT", 1.0, v), 2.2)
    base = mix_rgb(nodes, links, math_node(nodes, links, "MULTIPLY", low, 0.8), palette["deep"], tuple(c * 0.4 for c in palette["tint"]))
    # A darker plate under the label, so the label reads over the pattern.
    left, bottom, right, top = LABEL_BOX
    pu = map_range(nodes, links, math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", u, 0.5)),
                   (right - left) / CARD_W / 2 + 0.02, (right - left) / CARD_W / 2 - 0.04)
    centre_v = ((top + bottom) / 2 + CARD_H / 2) / CARD_H
    pv = map_range(nodes, links, math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", v, centre_v)),
                   (top - bottom) / CARD_H / 2 + 0.01, (top - bottom) / CARD_H / 2 - 0.02)
    plate = math_node(nodes, links, "MULTIPLY", pu, pv)
    base = mix_rgb(nodes, links, math_node(nodes, links, "MULTIPLY", plate, 0.75), base, (0.0, 0.0, 0.0))

    # Guilloché, as on a banknote: two families of fine wavy rings around
    # the rank letter that weave into a rosette, fading toward the edges.
    du = math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "SUBTRACT", u, 0.5), CARD_W)
    dv = math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "SUBTRACT", v, 0.68), CARD_H)
    radius = math_node(nodes, links, "SQRT", math_node(nodes, links, "ADD",
                       math_node(nodes, links, "MULTIPLY", du, du), math_node(nodes, links, "MULTIPLY", dv, dv)))
    angle = math_node(nodes, links, "ARCTAN2", dv, du)
    lines = None
    for sign in (1.0, -1.0):
        wave = math_node(nodes, links, "SINE", math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", angle, 14.0),
                                                          math_node(nodes, links, "MULTIPLY", radius, 4.0 * sign)))
        ring = math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", radius, 9.0), math_node(nodes, links, "MULTIPLY", wave, 0.32))
        stripes = math_node(nodes, links, "FRACT", ring)
        family = map_range(nodes, links, math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", stripes, 0.5)), 0.44, 0.5)
        lines = family if lines is None else math_node(nodes, links, "MAXIMUM", lines, family)
    field = radius
    lines = math_node(nodes, links, "MULTIPLY", lines, map_range(nodes, links, radius, 2.0, 0.3, 0.35, 1.0))
    lines = math_node(nodes, links, "MULTIPLY", lines, math_node(nodes, links, "SUBTRACT", 1.0, math_node(nodes, links, "MULTIPLY", plate, 0.9)))

    # Iridescence: the hue follows position and the viewing angle, so it
    # slides across the card as it tilts.
    weight = nodes.new("ShaderNodeLayerWeight")
    weight.inputs["Blend"].default_value = 0.3
    geometry = nodes.new("ShaderNodeNewGeometry")
    incoming = nodes.new("ShaderNodeSeparateXYZ")
    links.new(geometry.outputs["Incoming"], incoming.inputs[0])
    hue = math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", u, 1.1), math_node(nodes, links, "MULTIPLY", v, 0.7))
    hue = math_node(nodes, links, "ADD", hue, math_node(nodes, links, "MULTIPLY", field, 0.35))
    hue = math_node(nodes, links, "ADD", hue, math_node(nodes, links, "MULTIPLY", incoming.outputs["X"], 2.2))
    hue = math_node(nodes, links, "ADD", hue, math_node(nodes, links, "MULTIPLY", incoming.outputs["Z"], 1.6))
    hue = math_node(nodes, links, "FRACT", math_node(nodes, links, "ADD", hue, math_node(nodes, links, "MULTIPLY", weight.outputs["Facing"], 0.8)))
    rainbow = nodes.new("ShaderNodeCombineColor")
    rainbow.mode = "HSV"
    links.new(hue, rainbow.inputs[0])
    rainbow.inputs[1].default_value = 0.55
    rainbow.inputs[2].default_value = 1.0
    # Muted: the print sits back so the rank, label and stars lead.
    holo = mix_rgb(nodes, links, 0.6, rainbow.outputs[0], palette["metal"])

    # Metal frame: an outer band and a thin inner line.
    frame = card_frame_mask(nodes, links, uv_sep, ((0.1, 0.022), (0.17, 0.006)))

    # Shine sweep: a soft diagonal band whose position is keyed per frame.
    sweep_value = nodes.new("ShaderNodeValue")
    sweep_value.name = "Sweep"
    sweep_value.outputs[0].default_value = -1.0
    diagonal = math_node(nodes, links, "ADD", u, math_node(nodes, links, "MULTIPLY", v, 0.45))
    sweep = map_range(nodes, links, math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", diagonal, sweep_value.outputs[0])), 0.18, 0.0)
    sweep = math_node(nodes, links, "MULTIPLY", sweep, sweep)

    # The print is also inked faintly into the base, like foil stamping.
    base = mix_rgb(nodes, links, math_node(nodes, links, "MULTIPLY", lines, 0.18), base, palette["metal"])
    color = mix_rgb(nodes, links, frame, base, palette["metal"])
    links.new(color, bsdf.inputs["Base Color"])
    links.new(frame, bsdf.inputs["Metallic"])
    links.new(map_range(nodes, links, frame, 0, 1, 0.32, 0.18, False), bsdf.inputs["Roughness"])
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.09

    line_glow = math_node(nodes, links, "MULTIPLY", lines, 0.22 * tier["holo"])
    # Glitter: fine flecks that catch the light at their own angle, so they
    # twinkle as the card tilts.
    flecks = nodes.new("ShaderNodeTexVoronoi")
    flecks.inputs["Scale"].default_value = 140
    links.new(coords.outputs["UV"], flecks.inputs["Vector"])
    fleck_rgb = nodes.new("ShaderNodeSeparateColor")
    links.new(flecks.outputs["Color"], fleck_rgb.inputs[0])
    angle = math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", incoming.outputs["X"], 9.0),
                      math_node(nodes, links, "MULTIPLY", incoming.outputs["Z"], 7.0))
    phase = math_node(nodes, links, "FRACT", math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", fleck_rgb.outputs[0], 13.0), angle))
    glitter = map_range(nodes, links, phase, 0.965, 1.0)
    glitter = math_node(nodes, links, "MULTIPLY", glitter, map_range(nodes, links, flecks.outputs["Distance"], 0.25, 0.05))
    glitter = math_node(nodes, links, "MULTIPLY", glitter, math_node(nodes, links, "SUBTRACT", 1.0, plate))
    line_glow = math_node(nodes, links, "ADD", line_glow, math_node(nodes, links, "MULTIPLY", glitter, 2.5 * tier["holo"]))
    line_glow = math_node(nodes, links, "MULTIPLY", line_glow, math_node(nodes, links, "SUBTRACT", 1.0, frame))
    emission = holo
    # The sweep catches the metal of the print and the frame, and only grazes the
    # dark card stock between, as a light passing over a foil card does.
    catch = math_node(nodes, links, "ADD", math_node(nodes, links, "MULTIPLY", lines, 1.5), math_node(nodes, links, "MULTIPLY", frame, 1.6))
    catch = math_node(nodes, links, "ADD", catch, 0.09)
    strength = math_node(nodes, links, "ADD", line_glow, math_node(nodes, links, "MULTIPLY", sweep, catch))
    # The gilded frame glows faintly, so it reads even with little to reflect.
    strength = math_node(nodes, links, "ADD", strength, math_node(nodes, links, "MULTIPLY", frame, 0.5))
    emission = mix_rgb(nodes, links, frame, emission, palette["metal"])
    links.new(mix_rgb(nodes, links, math_node(nodes, links, "MULTIPLY", sweep, 0.45), emission, (1, 1, 1)), bsdf.inputs["Emission Color"])
    links.new(strength, bsdf.inputs["Emission Strength"])
    links.new(bsdf.outputs[0], output.inputs["Surface"])
    return material


def back_material(palette, emblem):
    """Midnight back with fine gold diamond lines and a metal frame. The same
    at every rarity, so the back gives nothing away."""
    material, nodes, links = node_material("Back")
    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    coords = nodes.new("ShaderNodeTexCoord")
    uv_sep = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coords.outputs["UV"], uv_sep.inputs[0])
    u, v = uv_sep.outputs["X"], uv_sep.outputs["Y"]
    du = math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "SUBTRACT", u, 0.5), CARD_W))
    dv = math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "MULTIPLY", math_node(nodes, links, "SUBTRACT", v, 0.5), CARD_H))
    diamond = math_node(nodes, links, "ADD", du, math_node(nodes, links, "MULTIPLY", dv, 0.72))
    rings = math_node(nodes, links, "FRACT", math_node(nodes, links, "MULTIPLY", diamond, 7.0))
    lines = map_range(nodes, links, math_node(nodes, links, "ABSOLUTE", math_node(nodes, links, "SUBTRACT", rings, 0.5)), 0.43, 0.5)
    # The lines fade toward the centre emblem.
    lines = math_node(nodes, links, "MULTIPLY", lines, map_range(nodes, links, diamond, 0.8, 1.1))
    frame = card_frame_mask(nodes, links, uv_sep, ((0.1, 0.022), (0.17, 0.006)))
    metal = math_node(nodes, links, "MAXIMUM", math_node(nodes, links, "MULTIPLY", lines, 0.8), frame)
    metal = math_node(nodes, links, "MAXIMUM", metal, print_mask(nodes, links, coords.outputs["UV"], emblem))
    gold = (1.0, 0.74, 0.32)
    links.new(mix_rgb(nodes, links, metal, (0.006, 0.01, 0.03), gold), bsdf.inputs["Base Color"])
    links.new(map_range(nodes, links, metal, 0, 1, 0.3, 1.0, False), bsdf.inputs["Metallic"])
    bsdf.inputs["Roughness"].default_value = 0.25
    # A satin coat: a mirror coat flashes the softboxes white as the card turns.
    bsdf.inputs["Coat Weight"].default_value = 0.4
    bsdf.inputs["Coat Roughness"].default_value = 0.2
    links.new(bsdf.outputs[0], output.inputs["Surface"])
    return material


def build_card(scene, rarity, palette, tier, emblem):
    card = link(scene, card_mesh())
    card.data.materials.append(face_material(rarity, palette, tier))
    card.data.materials.append(back_material(palette, emblem))
    card.data.materials.append(metal_material("Edge", palette["metal"], 0.25))

    gold = metal_material("Gold", palette["metal"], 0.2, palette["glow"], 0.6)
    # The stars glow warm at every rarity, so they read on any face.
    star_gold = metal_material("StarGold", (1.0, 0.8, 0.35), 0.15, (1.0, 0.55, 0.06), 0.9)
    face_y = -CARD_T / 2

    # Text extrudes both ways from its plane, so it sits a full depth out
    # from the face; otherwise it would poke through the back.
    rank = link(scene, text_object("Rank", palette["rank"], 1.6, 0.004, gold))
    rank.data.shear = 0.18
    rank.parent = card
    rank.location = (0, face_y - 0.0065, RANK_Z)

    # Thin rules above and below the label area.
    for index, z in enumerate((LABEL_BOX[3] + 0.02, LABEL_BOX[1] - 0.02)):
        rule = link(scene, extrude_outline(f"Rule{index}", [(-0.78, -0.007), (0.78, -0.007), (0.78, 0.007), (-0.78, 0.007)], 0.003))
        rule.data.materials.append(gold)
        # Enough points to bend with the card.
        fine = rule.modifiers.new("Fine", "SUBSURF")
        fine.subdivision_type = "SIMPLE"
        fine.levels = fine.render_levels = 4
        rule.parent = card
        rule.location = (0, face_y - 0.004, z)
        for side in (-1, 1):
            gem = link(scene, extrude_outline(f"RuleGem{index}{side}", star_outline(4, 0.05, 0.016), 0.003))
            gem.data.materials.append(gold)
            gem.parent = card
            gem.location = (side * 0.86, face_y - 0.004, z)

    # Stars, stamped in one by one after the landing.
    stars = []
    spacing = 0.4  # starSpacing in cardpack.go
    for i in range(rarity):
        star = link(scene, extrude_outline(f"Star{i}", star_outline(5, 0.17, 0.072), 0.005))
        star.data.materials.append(star_gold)
        star.parent = card
        x = (i - (rarity - 1) / 2) * spacing
        appear = STARS_START + i * STAR_STEP

        def star_pose(s, appear=appear, x=x):
            p = progress(s, appear, appear + 0.28)
            pop = 0 if p <= 0 else (1.45 * math.sin(p * math.pi * 0.62) / math.sin(math.pi * 0.62) if p < 0.6 else lerp(1.45, 1.0, smooth((p - 0.6) / 0.4)))
            return (x, face_y - 0.006 - 0.25 * (1 - p) * (p > 0), STARS_Z), (0, 0, (1 - p) * 1.4), max(pop, 0.0001)

        bake(star, frames_between(appear - 0.1, appear + 0.4), star_pose)
        stars.append((star, appear, x))

    flex_card(scene, card)
    build_core(scene, card, palette, tier)
    return card, stars


# --- the pack -------------------------------------------------------------


# Where the right-side tear runs: between the card's edge and the side seam.
TEAR_X = 1.245


def tear_x(z):
    """The ragged line of the tear down the right side; it wanders more where
    it rips through the stiffer crimped seals."""
    amp = 0.03 if abs(z) > PACK_H / 2 - SEAL else 0.014
    wander = 0.6 * math.sin(z * 41.3 + 0.7) + 0.4 * math.sin(z * 97.1 + 2.1)
    return TEAR_X + amp * wander + 0.012 * math.sin(z * 3.1)


def front_z(s):
    """Height the tear has reached, running from the top seal down."""
    return PACK_H / 2 + 0.05 - (PACK_H + 0.1) * torn_fraction(s)


def strip_grip(s):
    """Where the strip's top corner is pulled to, in pack space: up and out at
    first, then over toward the camera and down, always about a strip's length
    from the tear front, with some slack for the foil to curl."""
    torn = torn_fraction(s)
    length = (PACK_H + 0.1) * torn
    angle = math.radians(25 + 125 * torn)
    reach = length * lerp(0.95, 0.66, torn)
    out = Vector((0.34, -0.94, 0)) * math.sin(angle) + Vector((0, 0, 1)) * math.cos(angle)
    return Vector((TEAR_X + 0.12, 0, PACK_H / 2 - length)) + out * reach


def foil_cache(folder):
    """Path of the simulated foil, simulating it if the folder has none. Every
    rarity tears the same pack."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "foil.npz")
    if not os.path.exists(path):
        pouch = foil_sim.Pouch(width=PACK_W, height=PACK_H, seal=SEAL, tear_x=tear_x, card_w=CARD_W, card_h=CARD_H,
                               thickness=PACK_THICKNESS, floor=FLOOR_Z)
        motion = foil_sim.Motion(pack=lambda s: np.array(pack_matrix(s)), card=lambda s: np.array(card_matrix(s)),
                                 grip=lambda s: np.array(strip_grip(s)), front=front_z, tear_start=TUGS[0][0],
                                 tear_end=TEAR, let_go=CARD_CLEAR + 0.08, end=PACK_GONE)
        points, layout = foil_sim.simulate(pouch, motion, FPS, frame_at(PACK_GONE) + 1, log=lambda text: print(text, flush=True))
        np.savez(path, points=points, **layout)
    return path


def render_prints(folder):
    """Draws what is stamped on the foil, and the emblem on the card's back,
    as white-on-black images: printed, they bend with what carries them."""
    paths = []
    for name, width, height, scale in (("pack-print", PACK_W, PACK_H, 0.5), ("card-emblem", CARD_W, CARD_H, 0.46)):
        path = os.path.join(folder, f"{name}.png")
        paths.append(path)
        if os.path.exists(path):
            continue
        scene = bpy.data.scenes.new(f"{PREFIX}Print")
        scene.render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = 16
        scene.view_settings.view_transform = "Raw"
        scene.render.resolution_x, scene.render.resolution_y = round(width * 400), round(height * 400)
        scene.world = bpy.data.worlds.new(f"{PREFIX}PrintWorld")
        scene.world.color = (0, 0, 0)
        material, nodes, links = node_material("Ink")
        emission = nodes.new("ShaderNodeEmission")
        links.new(emission.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
        for piece, loops in moon_cat_emblem(scale):
            shape = link(scene, flat_shape(f"Print{piece}", loops, 0.002, material))
            shape.location.z = 0.3 if name == "pack-print" else 0.0
        if name == "pack-print":
            title = link(scene, text_object("PrintTitle", "WISH", 0.42, 0.001, material))
            title.data.space_character = 1.4
            title.location.z = -0.85
        data = bpy.data.cameras.new(f"{PREFIX}Print")
        data.type = "ORTHO"
        data.ortho_scale = max(width, height)
        scene.camera = link(scene, bpy.data.objects.new(f"{PREFIX}Print", data))
        scene.camera.location = (0, -5, 0)
        scene.camera.rotation_euler = (math.pi / 2, 0, 0)
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True, scene=scene.name)
    return paths


def print_mask(nodes, links, vector, path):
    """The brightness of a printed image at the given coordinates."""
    image = nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(path, check_existing=True)
    image.image.colorspace_settings.name = "Non-Color"
    image.extension = "CLIP"
    links.new(vector, image.inputs["Vector"])
    return image.outputs["Color"]


def foil_material(pack_print):
    """Printed metal foil: midnight blue with a holographic sunburst, gold
    stamping, crimped seals with a zigzag cut, bare silver inside, and a pale
    stretched lip where it has torn."""
    material, nodes, links = node_material("Foil")
    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")

    def m(operation, a=None, b=None):
        return math_node(nodes, links, operation, a, b)

    coords = nodes.new("ShaderNodeTexCoord")
    space = nodes.new("ShaderNodeVectorMath")
    space.operation = "MULTIPLY"
    space.inputs[1].default_value = (PACK_W, PACK_H, 1.0)
    links.new(coords.outputs["UV"], space.inputs[0])
    centred = nodes.new("ShaderNodeSeparateXYZ")
    links.new(space.outputs[0], centred.inputs[0])
    x, z = m("SUBTRACT", centred.outputs["X"], PACK_W / 2), m("SUBTRACT", centred.outputs["Y"], PACK_H / 2)
    edge = nodes.new("ShaderNodeAttribute")
    edge.attribute_name = "edge"

    # Crimped seals: fine upright ridges, pressed hard.
    in_seal = map_range(nodes, links, m("ABSOLUTE", z), PACK_H / 2 - SEAL - 0.01, PACK_H / 2 - SEAL + 0.02)
    ridges = m("MULTIPLY", m("SINE", m("MULTIPLY", x, 2 * math.pi / 0.06)), in_seal)
    # The finest handling marks; foil_sim makes the folds you can see.
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 7.0
    noise.inputs["Detail"].default_value = 5
    noise.inputs["Roughness"].default_value = 0.6
    links.new(space.outputs[0], noise.inputs["Vector"])
    stamped = print_mask(nodes, links, coords.outputs["UV"], pack_print)
    stripe = None
    for center in (PACK_H / 2 - SEAL - 0.16, PACK_H / 2 - SEAL - 0.22):
        band = map_range(nodes, links, m("ABSOLUTE", m("SUBTRACT", m("ABSOLUTE", z), center)), 0.015, 0.009)
        stripe = band if stripe is None else m("MAXIMUM", stripe, band)
    gold = m("MAXIMUM", stamped, stripe)
    height = m("ADD", m("MULTIPLY", ridges, 0.011), m("MULTIPLY", noise.outputs["Fac"], 0.006))
    height = m("ADD", height, m("MULTIPLY", gold, 0.006))
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.8
    bump.inputs["Distance"].default_value = 1.0
    links.new(height, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # The sunburst: rays from the emblem whose colour runs with the angle you
    # see them at, as a diffraction foil's does.
    dz = m("SUBTRACT", z, 0.3)
    angle = m("ARCTAN2", dz, x)
    radius = m("SQRT", m("ADD", m("MULTIPLY", x, x), m("MULTIPLY", dz, dz)))
    ray = m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("MULTIPLY", angle, 36 / (2 * math.pi))), 0.5))
    ray = map_range(nodes, links, ray, 0.2, 0.3)
    geometry = nodes.new("ShaderNodeNewGeometry")
    tilt = nodes.new("ShaderNodeVectorMath")
    tilt.operation = "DOT_PRODUCT"
    links.new(geometry.outputs["Incoming"], tilt.inputs[0])
    links.new(bump.outputs["Normal"], tilt.inputs[1])
    hue = m("FRACT", m("ADD", m("MULTIPLY", tilt.outputs["Value"], 2.6), m("ADD", m("MULTIPLY", angle, 0.32), m("MULTIPLY", radius, 0.25))))
    rainbow = nodes.new("ShaderNodeCombineColor")
    rainbow.mode = "HSV"
    links.new(hue, rainbow.inputs[0])
    rainbow.inputs[1].default_value = 0.72
    rainbow.inputs[2].default_value = 0.75
    window = m("MULTIPLY", map_range(nodes, links, radius, 0.7, 0.95), map_range(nodes, links, m("ABSOLUTE", z), PACK_H / 2 - SEAL - 0.22, PACK_H / 2 - SEAL - 0.28))
    base = mix_rgb(nodes, links, m("MULTIPLY", m("ADD", m("MULTIPLY", ray, 0.42), 0.12), window), (0.07, 0.12, 0.36), rainbow.outputs[0])
    base = mix_rgb(nodes, links, gold, base, (1.0, 0.7, 0.27))
    base = mix_rgb(nodes, links, geometry.outputs["Backfacing"], base, (0.86, 0.87, 0.9))

    # Above the tear front, which is keyed, the torn lip shows its raw core.
    front = nodes.new("ShaderNodeValue")
    front.name = "Front"
    front.outputs[0].default_value = PACK_H
    fray = nodes.new("ShaderNodeTexNoise")
    fray.inputs["Scale"].default_value = 26.0
    fray.inputs["Detail"].default_value = 3
    links.new(space.outputs[0], fray.inputs["Vector"])
    torn = m("GREATER_THAN", z, front.outputs[0])
    lip = m("MULTIPLY", torn, m("LESS_THAN", edge.outputs["Fac"], m("MULTIPLY", fray.outputs["Fac"], 0.055)))
    links.new(mix_rgb(nodes, links, lip, base, (0.93, 0.93, 0.95)), bsdf.inputs["Base Color"])
    links.new(m("SUBTRACT", 1.0, m("MULTIPLY", lip, 0.75)), bsdf.inputs["Metallic"])
    rough = m("ADD", 0.17, m("MULTIPLY", noise.outputs["Fac"], 0.12))
    rough = m("ADD", rough, m("MULTIPLY", geometry.outputs["Backfacing"], 0.12))
    links.new(m("ADD", rough, m("MULTIPLY", lip, 0.3)), bsdf.inputs["Roughness"])

    # Cut away: the zigzag at both ends, and nicks along the torn lip.
    zigzag = m("MULTIPLY", m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("DIVIDE", x, 0.1)), 0.5)), 0.12)
    beyond = m("GREATER_THAN", m("ABSOLUTE", z), m("SUBTRACT", PACK_H / 2, zigzag))
    nick = m("MULTIPLY", torn, m("LESS_THAN", edge.outputs["Fac"], m("MULTIPLY", m("SUBTRACT", fray.outputs["Fac"], 0.45), 0.07)))
    links.new(m("SUBTRACT", 1.0, m("MAXIMUM", beyond, nick)), bsdf.inputs["Alpha"])
    links.new(bsdf.outputs[0], output.inputs["Surface"])
    for frame in frames_between(TUGS[0][0], TEAR):
        key_value(front.outputs[0], frame, front_z(seconds_at(frame)))
    return material


# --- choreography shared by the pack, the strip and the card ---------------


def pack_yaw(s):
    """The closed pack winds back a little, turns once about its upright
    axis, overshoots and settles."""
    wind, turn, settle, _ = PACK_TURN
    back = math.radians(-12)
    if s < wind:
        return 0.0
    if s < turn:
        return back * smooth(progress(s, wind, turn))
    if s < settle:
        return lerp(back, 2 * math.pi + math.radians(8), smooth(progress(s, turn, settle)))
    t = s - settle
    return 2 * math.pi + math.radians(8) * math.exp(-t / 0.07) * math.cos(2 * math.pi * t / 0.22)


def pack_slide(s):
    """How far the pack has slid off the card, along its own -X."""
    u = min(2.0, max(0.0, (s - SLIDE_START) / SLIDE_TIME))
    return 6.6 * u ** 1.8


def pack_roll(s):
    """The pack's counter-clockwise turn (from the camera) as it slides off,
    which also tips its path down to the left."""
    return -PACK_ROLL * smooth(clamp01((pack_slide(s) - ROLL_FROM) / (ROLL_TO - ROLL_FROM)))


def pack_base(s):
    """The pack's centre before the tear: a float, a tremble that builds
    toward the tear, and a yank down with each tug."""
    bob = 0.05 * math.sin(s * 2.4)
    tremble = 0.0
    if TREMBLE_START <= s < TEAR:
        amp = 0.02 * smooth(progress(s, TREMBLE_START, TUGS[0][0])) * (1 - progress(s, TEAR - 0.1, TEAR))
        tremble = amp * math.sin(s * 66)
    jolt = sum(-0.08 * math.sin(math.pi * progress(s, start, start + 0.2)) for start, _, _ in TUGS)
    return Vector((tremble * 3, PACK_Y, bob + jolt))


def card_drag(s):
    """How far friction pulls the card along with the pack before it slips
    free and springs back, along X."""
    pulled = -0.16 * smooth(progress(s, SLIDE_START, SLIDE_START + 0.22))
    if s < CARD_CLEAR - 0.12:
        return pulled
    t = s - (CARD_CLEAR - 0.12)
    return pulled * math.exp(-t / 0.12) * math.cos(2 * math.pi * t / 0.42)


def card_hold(s):
    """Where the card waits after the tear: where the pack let go of it,
    dragged a little by the foil and drifting up as it comes free."""
    held = pack_base(min(s, TEAR))
    held.x += card_drag(s)
    held.z += 0.22 * smooth(progress(s, SLIDE_START, SLIDE_START + 0.5))
    # It gathers itself before it leaps.
    held.z -= 0.16 * math.sin(math.pi * progress(s, CARD_CLEAR - 0.15, SPIN_START + 0.22))
    return held


def pack_matrix(s):
    """The world matrix of the hold on the pack. After the tear it follows from
    the held card, so the pack slides off along its own -X, out through the
    slit. The foil itself lags and swings behind it (foil_sim)."""
    sway = 0.03 * math.sin(s * 1.3) * (1 - progress(s, TEAR - 0.3, TEAR))
    roll = pack_roll(s)
    tilt = Matrix.Rotation(sway, 4, "X")
    yaw = Matrix.Rotation(pack_yaw(s), 4, "Z")
    if s < TEAR:
        # The strip's pull leans the pack into each tug.
        lean = sum(math.radians(2.6) * math.sin(math.pi * progress(s, start, end + 0.12)) for start, end, _ in TUGS)
        return Matrix.Translation(pack_base(s)) @ Matrix.Rotation(lean, 4, "Y") @ yaw @ tilt
    turned = Matrix.Rotation(roll, 4, "Y") @ yaw
    held = card_hold(min(s, CARD_CLEAR - 0.12))
    return Matrix.Translation(held - turned.to_3x3() @ Vector((pack_slide(s), 0, 0))) @ turned


def build_pack(scene, foil, pack_print):
    """The simulated foil as one mesh, played from a point cache so Cycles can
    blur its motion."""
    data = np.load(foil)
    points = data["points"]
    pack = make_mesh("Pack", points[0].tolist(), data["faces"].tolist())
    mesh = pack.data
    mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), bool))
    corners = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    flat = data["flat"] / (PACK_W, PACK_H) + 0.5
    # The back is printed too, the right way round from behind.
    flat[:, 0] = np.where(data["layer"] > 0.5, 1 - flat[:, 0], flat[:, 0])
    mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", flat[corners].astype(np.float32).ravel())
    mesh.attributes.new("edge", "FLOAT", "POINT").data.foreach_set("value", data["edge"].astype(np.float32))
    mesh.materials.append(foil_material(pack_print))
    link(scene, pack)
    path = foil.replace(".npz", ".pc2")
    foil_sim.write_pc2(path, points, 1)
    cache = pack.modifiers.new("Foil", "MESH_CACHE")
    cache.cache_format = "PC2"
    cache.filepath = path
    cache.frame_start = 1
    smoother = pack.modifiers.new("Smooth", "SUBSURF")
    smoother.levels = smoother.render_levels = 1
    pack.cycles.use_deform_motion = True
    pack.cycles.motion_steps = 2
    for frame, hidden in ((1, False), (frame_at(PACK_GONE) - 1, False), (frame_at(PACK_GONE), True)):
        pack.hide_render = hidden
        pack.keyframe_insert("hide_render", frame=frame)
    return pack


def core_strength(s):
    """How brightly the card shines, 0 to 1: it wakes inside the closed pack,
    where no one can see it, blazes as the foil opens, and settles before it
    spins."""
    wake = smooth(progress(s, TREMBLE_START, TUGS[0][1]))
    surge = 1 + 0.5 * math.sin(math.pi * progress(s, TUGS[1][0], SLIDE_START + 0.1))
    flicker = 1 - 0.1 * (0.5 + 0.5 * math.sin(s * 47)) * (1 - progress(s, TEAR, SLIDE_START))
    calm = 1 - smooth(progress(s, SLIDE_START + 0.1, SPIN_START + 0.1))
    return wake * surge * flicker * calm / 1.5


def build_core(scene, card, palette, tier):
    """The light in the pack: a band around the card's rim. The foil is opaque,
    so it is seen only where the foil has torn."""
    outline = rounded_rect(CARD_W + 0.012, CARD_H + 0.012, CARD_RADIUS)
    n = len(outline)
    verts = [(x, -0.016, z) for x, z in outline] + [(x, 0.016, z) for x, z in outline]
    band = link(scene, make_mesh("Core", verts, [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]))
    material, nodes, links = node_material("Core")
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = (*[lerp(a, b, 0.25) for a, b in zip(palette["glow"], palette["core"])], 1)
    links.new(emission.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    band.data.materials.append(material)
    band.parent = card
    band.modifiers.new("Flex", "LATTICE").object = bpy.data.objects[f"{PREFIX}Flex"]
    for frame in ALL_FRAMES:
        strength = core_strength(seconds_at(frame))
        key_value(emission.inputs["Strength"], frame, tier["core"] * strength)
        band.hide_render = strength < 0.002
        band.keyframe_insert("hide_render", frame=frame)


# --- effects ----------------------------------------------------------------


def scrap(name, size, rng, material):
    """A torn bit of foil: a bent, irregular quad."""
    corners = [(rng.uniform(0.6, 1.0) * sx * size, rng.uniform(0.5, 1.0) * sz * size * 0.7) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    verts = [(x, rng.uniform(-0.25, 0.25) * size, z) for x, z in corners]
    obj = make_mesh(name, verts, [(0, 1, 2), (0, 2, 3)])
    obj.data.materials.append(material)
    return obj


def flutter(origin, velocity, drag, sway, phase, t):
    """Where a light scrap is t seconds after it is thrown: the air stops it
    quickly, then it sinks at a steady rate, rocking from side to side."""
    fall = GRAVITY / drag
    glide = (1 - math.exp(-drag * t)) / drag
    rock = sway * (1 - math.exp(-2.0 * t)) * math.sin(4.2 * t + phase)
    return origin + velocity * glide + Vector((rock, 0.4 * rock, -fall * (t - glide)))


def throw(scene, piece, start, life, path, spin, turn):
    """Keys a scrap that shows only while it flies."""
    piece.rotation_mode = "XYZ"

    def pose(s):
        t = max(0.0, s - start)
        return path(t), Euler([a + b * t for a, b in zip(turn, spin)]), None

    bake(piece, frames_between(start - 0.05, start + life), pose)
    for frame, hidden in ((1, True), (frame_at(start), False), (min(LAST_FRAME, frame_at(start + life)), start + life < TOTAL_SECONDS)):
        piece.hide_render = hidden
        piece.keyframe_insert("hide_render", frame=frame)


def build_scraps(scene, tier, seed):
    """Crumbs of foil that break off as the tear runs, lit by what comes out
    of the slit."""
    rng = random.Random(seed)
    silver = metal_material("Scrap", (0.9, 0.9, 0.93), 0.25)
    blue = metal_material("ScrapPrint", (0.1, 0.16, 0.42), 0.22)
    for i in range(tier["scraps"]):
        piece = link(scene, scrap(f"Scrap{i}", rng.uniform(0.012, 0.038), rng, silver if i % 3 else blue))
        first, last, _ = TUGS[0 if i % 4 == 0 else 1]
        start = rng.uniform(first + 0.02, last)
        z = max(-PACK_H / 2, min(PACK_H / 2, front_z(start)))
        origin = pack_matrix(start) @ Vector((tear_x(z), rng.uniform(-0.1, 0.05), z))
        velocity = Vector((rng.uniform(0.6, 5.0), rng.uniform(-4.0, 0.6), rng.uniform(-1.5, 4.5)))
        drag, sway, phase = rng.uniform(3.0, 6.0), rng.uniform(0.04, 0.14), rng.uniform(0, 6.3)
        throw(scene, piece, start, 2.2, lambda t, o=origin, v=velocity, d=drag, w=sway, p=phase: flutter(o, v, d, w, p, t),
              [rng.uniform(-16, 16) for _ in range(3)], [rng.uniform(0, 6.3) for _ in range(3)])


def build_burst(scene, palette, tier, seed):
    """Metal confetti blown out from behind the card as it stops; it hangs in
    the light and flutters down."""
    rng = random.Random(seed + 1)
    warm = tuple(lerp(a, b, 0.35) for a, b in zip(palette["metal"], palette["glow"]))
    mats = [metal_material("Confetti0", warm, 0.18), metal_material("Confetti1", palette["metal"], 0.12),
            metal_material("Confetti2", tuple(lerp(a, b, 0.5) for a, b in zip(palette["glow"], palette["core"])), 0.2)]
    for i in range(tier["burst"]):
        piece = link(scene, scrap(f"Confetti{i}", rng.uniform(0.02, 0.055), rng, mats[i % 3]))
        angle = rng.uniform(0, 2 * math.pi)
        origin = CARD_REST + Vector((math.cos(angle) * CARD_W * 0.35, rng.uniform(0.2, 0.6), math.sin(angle) * CARD_H * 0.35))
        speed = rng.uniform(4.0, 16.0)
        velocity = Vector((math.cos(angle) * speed, rng.uniform(-7.0, 5.0), math.sin(angle) * speed * 1.2 + 2.5))
        drag, sway, phase = rng.uniform(4.0, 9.0), rng.uniform(0.05, 0.2), rng.uniform(0, 6.3)
        start = LAND - 0.03 + rng.uniform(0, 0.08)
        throw(scene, piece, start, TOTAL_SECONDS, lambda t, o=origin, v=velocity, d=drag, w=sway, p=phase: flutter(o, v, d, w, p, t),
              [rng.uniform(-13, 13) for _ in range(3)], [rng.uniform(0, 6.3) for _ in range(3)])


def build_embers(scene, palette, tier, seed):
    """Dust hanging in the light; some of it glows and rises after the
    reveal."""
    rng = random.Random(seed + 2)
    dim = glow_material("Dust", (0.75, 0.8, 1.0), 1.2)
    hot = glow_material("Ember", palette["glow"], 14.0)
    total = 30 + tier["embers"]
    for i in range(total):
        after = i >= 30
        mote = link(scene, no_shadow(uv_sphere(f"Mote{i}", rng.uniform(0.006, 0.013), 8, 4)))
        mote.data.materials.append(hot if after else dim)
        x = rng.uniform(-2.2, 2.2)
        y = rng.uniform(-6.0, 3.5)
        z0 = rng.uniform(-3.0, 3.5) if not after else rng.uniform(-3.0, -1.0)
        rise = rng.uniform(0.05, 0.2) if not after else rng.uniform(0.5, 1.3)
        sway = rng.uniform(0.6, 1.6)
        phase = rng.uniform(0, 6.3)
        start = 0.0 if not after else LAND + rng.uniform(-0.1, 1.6)

        def pose(s, x=x, y=y, z0=z0, rise=rise, sway=sway, phase=phase, start=start, after=after):
            t = s - start
            if t < 0:
                return Vector((x, y, z0)), None, 0.0001
            location = Vector((x + 0.15 * math.sin(t * sway + phase), y, z0 + rise * t))
            twinkle = 0.75 + 0.25 * math.sin(t * 5 + phase)
            fade = smooth(clamp01(t / 0.4)) if after else 1.0
            return location, None, max(0.0001, twinkle * fade)

        bake(mote, frames_between(start - 0.05, TOTAL_SECONDS) if after else ALL_FRAMES, pose)


def plain_material(name, color, roughness, bump_scale, bump_height, specular=0.5):
    """A dull surface with some unevenness to it."""
    material, nodes, links = node_material(name)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Specular IOR Level"].default_value = specular
    coords = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = bump_scale
    noise.inputs["Detail"].default_value = 6
    links.new(coords.outputs["Object"], noise.inputs["Vector"])
    links.new(map_range(nodes, links, noise.outputs["Fac"], 0.35, 0.65, roughness * 0.7, roughness * 1.3), bsdf.inputs["Roughness"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = bump_height
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    links.new(bsdf.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    return material


def build_backdrop(scene):
    """A dark room: a polished floor that mirrors the show, and a far wall for
    the lights to fall on."""
    floor = link(scene, flat_quad("Floor", 40, 30))
    floor.rotation_euler = (-math.pi / 2, 0, 0)
    floor.location = (0, 0, FLOOR_Z)
    floor.data.materials.append(plain_material("Floor", (0.012, 0.014, 0.02), 0.22, 1.3, 0.01, 0.8))
    wall = link(scene, flat_quad("Wall", 40, 30))
    wall.location = (0, 8, 10)
    wall.data.materials.append(plain_material("Wall", (0.03, 0.032, 0.042), 0.8, 0.5, 0.05, 0.2))


def build_haze(scene):
    """Thin haze filling the room, so strong light draws beams in the air and
    whatever blocks it casts a shadow through them."""
    haze = link(scene, extrude_outline("Haze", [(-9, FLOOR_Z - 0.1), (9, FLOOR_Z - 0.1), (9, 8), (-9, 8)], 19.8))
    haze.modifiers.clear()
    haze.location.y = -12
    material, nodes, links = node_material("Haze")
    scatter = nodes.new("ShaderNodeVolumeScatter")
    scatter.inputs["Density"].default_value = 0.035
    scatter.inputs["Anisotropy"].default_value = 0.35
    links.new(scatter.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Volume"])
    haze.data.materials.append(material)
    # Nothing shines in it until the pack tears, and it is slow to render.
    for frame, hidden in ((1, True), (frame_at(TUGS[0][0]) - 1, False)):
        haze.hide_render = hidden
        haze.keyframe_insert("hide_render", frame=frame)


def build_world(scene):
    world = bpy.data.worlds.new(f"{PREFIX}World")
    world.use_nodes = True
    nodes, links = world.node_tree.nodes, world.node_tree.links
    nodes.clear()
    background = nodes.new("ShaderNodeBackground")
    background.inputs["Color"].default_value = (0.35, 0.45, 0.8, 1)
    background.inputs["Strength"].default_value = 0.012
    links.new(background.outputs[0], nodes.new("ShaderNodeOutputWorld").inputs["Surface"])
    scene.world = world


def build_blades(scene, light_at):
    """Uneven blades in front of the light behind the card. They split it into
    shafts that fan out round the card through the haze. Out of the camera's
    sight; only their shadows show."""
    rng = random.Random(4)
    verts, faces = [], []
    angle = 0.0
    while angle < 2 * math.pi - 0.12:
        width = rng.uniform(0.07, 0.24)
        end = min(angle + width, 2 * math.pi)
        base = len(verts)
        for a in (angle, end):
            verts += [(0.05 * math.cos(a), 0, 0.05 * math.sin(a)), (7 * math.cos(a), 0, 7 * math.sin(a))]
        faces.append((base, base + 1, base + 3, base + 2))
        angle = end + rng.uniform(0.05, 0.26)
    blades = link(scene, make_mesh("Blades", verts, faces))
    blades.location = light_at + Vector((0, -0.35, 0))
    blades.visible_camera = False
    blades.visible_glossy = False
    blades.data.materials.append(plain_material("Blades", (0.0, 0.0, 0.0), 0.9, 1.0, 0.0, 0.0))
    for frame, hidden in ((1, True), (frame_at(SPIN_START), False)):
        blades.hide_render = hidden
        blades.keyframe_insert("hide_render", frame=frame)
    return blades


def build_lights(scene, palette, tier):
    """A photographer's set: long softboxes either side that draw the foil's
    folds, one that slides across while the pack waits, and a coloured light
    behind that comes up with the card."""

    def light(name, kind, location, energy, color, size=(1.0, 1.0), target=(0, 0.5, 0)):
        data = bpy.data.lights.new(f"{PREFIX}{name}", kind)
        data.energy = energy
        data.color = color
        if kind == "AREA":
            data.shape = "RECTANGLE"
            data.size, data.size_y = size
        else:
            data.shadow_soft_size = size[0]
        obj = link(scene, bpy.data.objects.new(f"{PREFIX}{name}", data))
        obj.location = location
        obj.rotation_euler = (Vector(target) - Vector(location)).to_track_quat("-Z", "Y").to_euler()
        obj.visible_camera = False
        # Only the light of the show draws beams in the haze; the set lights
        # would fill the whole room with grey.
        obj.visible_volume_scatter = name == "Flash"
        return obj

    key = light("Key", "AREA", (-4.6, -4.2, 3.0), 420, (1.0, 0.94, 0.86), (1.3, 6.0))
    fill = light("Fill", "AREA", (4.8, -3.6, 0.6), 200, (0.7, 0.82, 1.0), (0.8, 6.0))
    top = light("Top", "AREA", (0, -1.5, 6.5), 260, (0.9, 0.94, 1.0), (5.0, 1.2))
    # Broad and dim, behind the camera: what the flat of the foil mirrors.
    front = light("Front", "AREA", (0, -13.5, 2.2), 360, (0.75, 0.84, 1.0), (9.0, 6.0))
    # A narrow slanted one there too: its reflection is the gleam that slides
    # over the card as it sways.
    gleam = light("Gleam", "AREA", (1.1, -13.0, 0.4), 85, (1.0, 0.98, 0.94), (0.7, 11.0))
    gleam.rotation_euler.rotate_axis("Z", math.radians(28))
    glint = light("Glint", "AREA", (-7, -7.0, 0.8), 320, (1.0, 0.97, 0.92), (0.5, 9.0))
    rims = [light(f"Rim{i}", "AREA", (side * 3.6, 4.2, 2.6), 0, NEUTRAL, (1.0, 5.0)) for i, side in enumerate((-1, 1))]
    # Washes the wall and floor behind the card.
    wash = light("Wash", "SPOT", (0, 3.0, -2.6), 0, palette["glow"], (0.4, 0.4), (0, 8, 1.2))
    wash.data.spot_size, wash.data.spot_blend = math.radians(120), 1.0
    pool = light("Pool", "AREA", (0, 4.5, 6.0), 900, (0.45, 0.6, 1.0), (4.0, 1.0), (0, 8, 1.5))
    # The flash of the landing, behind the card so it lights the confetti.
    at = CARD_REST + Vector((0, 1.3, 0.1))
    flash = light("Flash", "SPOT", tuple(at), 0, palette["shaft"], (0.05, 0.05), tuple(at + Vector((0, -1, 0))))
    # Wide, but not so wide that it slips past the blades.
    flash.data.spot_size, flash.data.spot_blend = math.radians(150), 0.35
    # The blades would cut a hard line across the floor; Wash lights it.
    unlit = bpy.data.collections.new(f"{PREFIX}Unlit")
    unlit.objects.link(bpy.data.objects[f"{PREFIX}Floor"])
    flash.light_linking.receiver_collection = unlit
    unlit.collection_objects[0].light_linking.link_state = "EXCLUDE"
    blades = build_blades(scene, flash.location)
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        reveal = smooth(progress(s, LAND - 0.35, LAND + 0.25))
        # The light behind builds as the card spins.
        charge = smooth(progress(s, SPIN_START + 0.1, LAND - 0.2))
        hit = math.exp(-max(0.0, s - LAND) / 0.28) if s >= LAND else smooth(progress(s, LAND - 0.1, LAND))
        for obj in rims:
            obj.data.energy = 140 + (700 * reveal + 500 * hit) * tier["back"]
            obj.data.color = hidden_glow(palette, s)
            obj.data.keyframe_insert("energy", frame=frame)
            obj.data.keyframe_insert("color", frame=frame)
        wash.data.energy = (700 * reveal + 900 * hit) * tier["back"]
        wash.data.keyframe_insert("energy", frame=frame)
        flash.data.energy = (500 * charge + 2200 * reveal + 6500 * hit) * tier["back"]
        flash.data.keyframe_insert("energy", frame=frame)
        blades.rotation_euler.y = 0.09 * s
        blades.keyframe_insert("rotation_euler", index=1, frame=frame)
        # The front lights give way to the light from the tear, then come back
        # up, softer, for the card.
        dip = smooth(progress(s, TUGS[0][0], TEAR)) * (1 - smooth(progress(s, CARD_CLEAR, LAND)))
        for obj, energy in ((key, 420), (fill, 200), (top, 260), (front, 360)):
            obj.data.energy = energy * (1 - 0.45 * dip) * lerp(1.0, 0.45 if obj is front else 0.7, reveal)
            obj.data.keyframe_insert("energy", frame=frame)
        # Colder light on the wall gives way to the rarity's.
        pool.data.energy = 900 * (1 - 0.85 * smooth(progress(s, TUGS[0][0], LAND)))
        pool.data.keyframe_insert("energy", frame=frame)
        glint.location.x = lerp(-7.0, 7.0, smooth(progress(s, 0.1, 1.15)))
        glint.keyframe_insert("location", index=0, frame=frame)
        glint.data.energy = 320 * (1 - smooth(progress(s, 1.0, 1.3)))
        glint.data.keyframe_insert("energy", frame=frame)
    set_linear(glint)
    set_linear(blades)


# --- motion ---------------------------------------------------------------


def shake(s, start, length, amplitude, rate):
    p = progress(s, start, start + length)
    if p <= 0 or p >= 1:
        return Vector((0, 0, 0))
    decay = (1 - p) ** 2 * amplitude
    return Vector((decay * math.sin(s * rate), 0, decay * math.sin(s * rate * 1.37 + 1.1)))


def card_spin(s):
    """The card's turn about its upright axis: it lies back to front in the
    pack, winds back a little, whips round 3.5 turns, and comes to rest face on
    with a last swing past."""
    wind = -math.radians(24) * smooth(progress(s, CARD_CLEAR - 0.1, SPIN_START + 0.1))
    if s < SPIN_START + 0.1:
        return math.pi + wind
    p = progress(s, SPIN_START + 0.1, LAND)
    turn = 1 - (1 - p ** 1.25) ** 2.2
    spin = lerp(math.pi + wind, 8 * math.pi, turn)
    t = max(0.0, s - LAND)
    return spin + math.radians(5) * math.exp(-t / 0.22) * math.sin(2 * math.pi * t / 0.7)


def card_bend(s):
    """How far the card bows out of flat, in Blender units at its sides. Flat
    before the label shows, since the label is drawn flat."""
    pull = 0.05 * math.sin(math.pi * progress(s, SLIDE_START, CARD_CLEAR))
    p = progress(s, SPIN_START, LABEL_IN[0])
    whip = -0.11 * math.sin(math.pi * p ** 0.7) * (1 - p) ** 0.5
    return pull + whip


def card_matrix(s):
    """Where the card is. Inside the pack it rides the pack's matrix, back to
    the camera; after the tear it hangs while the pack is dragged off it, then
    leaps toward the camera, spinning, and stops with its weight behind it."""
    if s < TEAR:
        return pack_matrix(s) @ Matrix.Rotation(math.pi, 4, "Z")
    p = progress(s, SPIN_START + 0.04, LAND)
    glide = ease_out_quart(p)
    # It spins up short of its place, then drives home and stops dead.
    location = card_hold(s).lerp(CARD_REST + Vector((0, 1.2, 0)), glide)
    location.y -= 1.2 * progress(s, LAND - 0.3, LAND) ** 2.4
    location.z += 0.42 * math.sin(math.pi * glide) * (1 - glide)
    tilt = 0.4 * math.sin(math.pi * p) * (1 - p)
    roll = math.radians(9) * math.sin(2 * math.pi * p) * (1 - p)
    # Pulled askew by the foil, and back.
    roll += 0.22 * card_drag(s)
    # Its momentum carries it a little past, toward the camera, and back.
    t = max(0.0, s - LAND)
    past = math.exp(-t / 0.16) * math.sin(2 * math.pi * t / 0.62)
    location.y -= 0.34 * past
    tilt -= 0.07 * past
    idle = smooth(progress(s, LAND + 0.1, LAND + 0.9))
    spin = card_spin(s)
    if idle > 0:
        location.z += idle * 0.035 * math.sin(t * 1.9)
        tilt += idle * 0.05 * math.sin(t * 1.3 + 0.4)
        spin += idle * 0.11 * math.sin(t * 0.95)
    rotation = Matrix.Rotation(roll, 4, "Y") @ Matrix.Rotation(spin, 4, "Z") @ Matrix.Rotation(tilt, 4, "X")
    return Matrix.Translation(location) @ rotation


def animate_card(card):
    bake_matrix(card, ALL_FRAMES, card_matrix)


def animate_sweeps(material):
    socket = material.node_tree.nodes["Sweep"].outputs[0]
    for frame in ALL_FRAMES:
        key_value(socket, frame, sweep_at(seconds_at(frame)))


def sweep_at(s):
    for start, end in SWEEPS:
        if start <= s <= end:
            return lerp(-0.4, 1.9, smooth(progress(s, start, end)))
    return -1.0


def label_opacity(s):
    return smooth(progress(s, *LABEL_IN))


def animate_camera(scene):
    data = bpy.data.cameras.new(f"{PREFIX}Camera")
    data.lens = 50
    data.sensor_fit = "VERTICAL"
    data.sensor_height = 36
    data.dof.use_dof = True
    # Shallow, so what drifts near the lens or the wall goes soft.
    data.dof.aperture_fstop = 0.4
    data.dof.aperture_blades = 7
    camera = link(scene, bpy.data.objects.new(f"{PREFIX}Camera", data))
    scene.camera = camera

    def camera_at(s):
        # A slow push in, a lean toward the tear, then in again for the card.
        y = lerp(CAMERA_START.y, -9.7, smooth(progress(s, 0.0, 1.5)))
        y = lerp(y, CAMERA_HOLD.y, smooth(progress(s, 2.8, LAND)))
        x = 0.5 * smooth(progress(s, 1.35, 1.95)) * (1 - smooth(progress(s, 2.2, 2.85)))
        z = lerp(CAMERA_START.z, CAMERA_HOLD.z, smooth(progress(s, 0.0, LAND)))
        location = Vector((x, y, z))
        location += shake(s, TUGS[0][0], 0.3, 0.03, 66) + shake(s, TUGS[1][1] - 0.05, 0.4, 0.06, 66) + shake(s, LAND, 0.5, 0.07, 64)
        location += Vector((0.05 * math.sin(s * 0.7), 0, 0.03 * math.sin(s * 0.9)))
        return location

    bake(camera, ALL_FRAMES, lambda s: (camera_at(s), Euler((math.pi / 2, 0, 0)), None))
    # Focus follows the pack, then the card.
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        target_y = PACK_Y if s < SPIN_START else lerp(PACK_Y, CARD_REST.y, ease_out_quart(progress(s, SPIN_START, LAND)))
        data.dof.focus_distance = target_y - camera_at(s).y
        data.dof.keyframe_insert("focus_distance", frame=frame)
    return camera


def setup_compositor(scene, tier):
    """What a lens adds to bright light: a little bloom, and streaks at the
    higher rarities."""
    tree = bpy.data.node_groups.new(f"{PREFIX}Compositor", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    layers = tree.nodes.new("CompositorNodeRLayers")
    layers.scene = scene
    bloom = tree.nodes.new("CompositorNodeGlare")
    bloom.inputs["Type"].default_value = "Bloom"
    bloom.inputs["Threshold"].default_value = 1.2
    bloom.inputs["Size"].default_value = 0.75
    bloom.inputs["Strength"].default_value = 0.55
    tree.links.new(layers.outputs["Image"], bloom.inputs["Image"])
    last = bloom
    if tier["streaks"]:
        star = tree.nodes.new("CompositorNodeGlare")
        star.inputs["Type"].default_value = "Streaks"
        star.inputs["Threshold"].default_value = 9
        star.inputs["Streaks"].default_value = 2
        star.inputs["Fade"].default_value = 0.92
        star.inputs["Strength"].default_value = 0.12
        tree.links.new(bloom.outputs["Image"], star.inputs["Image"])
        last = star
    out = tree.nodes.new("NodeGroupOutput")
    tree.links.new(last.outputs["Image"], out.inputs[0])
    scene.compositing_node_group = tree


# --- track export ---------------------------------------------------------


def write_track(scene, camera, card, path):
    """Everything the bot needs to draw over the clip. Per frame: the label
    box and the whole card on screen (corners top-left, top-right,
    bottom-right, bottom-left, in output pixels), how squarely the face points
    at the camera, the sweep position, and the label opacity. Once: when the
    card lands, and the label box in card UVs (left, top, right, bottom; v runs
    up) for matching the sweep."""
    left, bottom, right, top = LABEL_BOX
    face_y = -CARD_T / 2 - 0.002
    w, h = CARD_W / 2, CARD_H / 2

    def quad(matrix, x0, z0, x1, z1):
        out = []
        for x, z in ((x0, z1), (x1, z1), (x1, z0), (x0, z0)):
            ndc = world_to_camera_view(scene, camera, matrix @ Vector((x, face_y, z)))
            out += [round(ndc.x * WIDTH, 2), round((1 - ndc.y) * HEIGHT, 2)]
        return out

    frames = []
    for frame in ALL_FRAMES:
        scene.frame_set(frame)
        matrix = card.matrix_world
        normal = (matrix.to_3x3() @ Vector((0, -1, 0))).normalized()
        centre = matrix @ Vector((0, face_y, (top + bottom) / 2))
        facing = normal.dot((camera.matrix_world.translation - centre).normalized())
        s = seconds_at(frame)
        frames.append({"q": quad(matrix, left, bottom, right, top), "c": quad(matrix, -w, -h, w, h),
                       "f": round(facing, 4), "s": round(sweep_at(s), 4), "a": round(label_opacity(s), 4)})
    track = {
        "width": WIDTH, "height": HEIGHT, "fps": FPS, "land": LAND,
        "labelUV": [round((left + w) / CARD_W, 4), round((top + h) / CARD_H, 4),
                    round((right + w) / CARD_W, 4), round((bottom + h) / CARD_H, 4)],
        "frames": frames,
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(track, handle, separators=(",", ":"))
        handle.write("\n")


# --- build and render -------------------------------------------------------


def build(rarity, foil, seed=11):
    """foil is the path of the simulated pack (see foil_cache)."""
    reset()
    random.seed(seed)
    palette, tier = PALETTES[rarity], TIERS[rarity]
    pack_print, emblem = render_prints(os.path.dirname(foil))
    scene = new_scene()
    build_world(scene)
    build_backdrop(scene)
    build_haze(scene)
    build_lights(scene, palette, tier)
    card, _ = build_card(scene, rarity, palette, tier, emblem)
    animate_card(card)
    animate_sweeps(card.data.materials[0])
    build_pack(scene, foil, pack_print)
    build_scraps(scene, tier, seed)
    build_burst(scene, palette, tier, seed)
    build_embers(scene, palette, tier, seed)
    camera = animate_camera(scene)
    setup_compositor(scene, tier)
    if bpy.context.window is not None:
        bpy.context.window.scene = scene
    return scene, camera, card


def render(scene, camera, card, out_dir, only_frames=None, percent=100, missing=False):
    os.makedirs(out_dir, exist_ok=True)
    write_track(scene, camera, card, os.path.join(out_dir, "track.json"))
    if only_frames == []:
        return
    scene.render.resolution_percentage = percent
    for frame in only_frames or ALL_FRAMES:
        path = os.path.join(out_dir, f"frame-{frame:04d}.png")
        if missing and os.path.exists(path):
            continue
        scene.frame_set(frame)
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True, scene=scene.name)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Render the /gacha card-pack wish frames.")
    parser.add_argument("--rarity", type=int, choices=(3, 4, 5), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--frames", help="comma-separated frame numbers to render, for a quick look")
    parser.add_argument("--percent", type=int, default=100, help="render scale, for a quick look")
    parser.add_argument("--foil", help="folder that keeps the simulated pack, to share it between runs (default: --out)")
    parser.add_argument("--missing", action="store_true", help="keep the frames already in --out and render the rest")
    parser.add_argument("--device", choices=("auto", "gpu", "cpu"), default="auto",
                        help="auto takes the GPU and falls back to the CPU; gpu fails without one")
    parser.add_argument("--track-only", action="store_true", help="write track.json and render nothing")
    args = parser.parse_args(argv)
    only = [int(f) for f in args.frames.split(",")] if args.frames else None
    if args.track_only:
        only = []
    foil = foil_cache(os.path.abspath(args.foil or args.out))
    scene, camera, card = build(args.rarity, foil, args.seed)
    if not args.track_only:
        use_device(scene, args.device)
    render(scene, camera, card, args.out, only, args.percent, args.missing)


if __name__ == "__main__" and bpy.app.background:
    main()
