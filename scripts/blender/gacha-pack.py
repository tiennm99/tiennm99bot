"""Builds and renders the pre-rendered clips of the /gacha card-pack wish.

One clip per rarity. A printed foil pack, stamped with a cat's face, floats in
a dark, hazy room and turns once. The cat's eyes light up; the pack trembles,
and a strip is pulled off its right side from top to bottom in two tugs. The
foil is simulated (foil_sim.py), so it creases, curls and gapes as it tears.
The card inside shines, and the scene is path traced, so the light gets out
only where the foil has torn. The pack is dragged off the card to the left.

The card turns once, showing the cat on both sides, then stops with its back
to the camera and stares. It blinks twice, and each blink may change the
colour of its eyes and of the whole room: that is where the rarity comes out,
and nothing shows it sooner. The light sinks for a moment, the card snaps
round to its holographic face, the stars come up one by one, and the rank
letter is stamped on last. The bot's cardpack package draws the label onto the
card and adds the flashes of the landing and of the stamp on top.

Besides the frames, the script writes track.json: for every frame, where the
card's label area lands on screen, how squarely the face points at the camera,
how far the shine sweep has crossed the card, and how visible the label is;
and when the card lands and the rank letter hits it.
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

# Seconds from the start of the clip. The bot's star glows use STARS_START and
# STAR_STEP too (cardpack.go); change them together. It reads LAND and RANK_AT
# from the track.
# The closed pack turns once, its eyes light up, and it is torn down its right
# side in two tugs; the strip snaps off at TEAR. The card stays upright while
# the pack slides off it to the left, turning as it goes and dropping away down
# left. Then the card makes one full turn, stares and blinks twice (BLINKS is
# when the eyes are fully shut), recoils through BREATH, and snaps half a turn
# to LAND face on.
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
SPIN_START, LAND = 2.78, 4.30
SPIN = (2.88, 3.40)
BLINKS = (107 / 30, 115 / 30)
BLINK_BLEND = 0.10  # the new colour comes in over this long after a blink
BREATH = (121 / 30, 4.10)
SNAP_START = 4.10
LABEL_IN = (4.30, 133 / 30)
STARS_START, STAR_STEP = 4.60, 0.12
RANK_AT = {3: 5.10, 4: 5.20, 5: 5.40}
SWEEPS = ((5.55, 6.15), (6.35, 6.95))

# Card size in Blender units; its face looks toward -Y when unrotated.
# Thin as a playing card. cardpack.go repeats CARD_W, CARD_H, CARD_RADIUS,
# RANK_Z and STARS_Z to keep its light behind the card, on the letter and on
# the stars.
CARD_W, CARD_H, CARD_T = 2.4, 3.36, 0.01
CARD_RADIUS = 0.15
# The label area on the face, in card units from its centre. Go fits the
# label inside it.
LABEL_BOX = (-1.0, -0.62, 1.0, -0.06)  # left, bottom, right, top
RANK_Z = 0.62
STARS_Z = -0.98
# The cat on the card's back: how much the drawing is scaled, and the height of
# its origin.
BACK_CAT_SCALE, BACK_CAT_Z = 0.66, -0.07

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

# eye is deeper than glow: the cat's eyes shine so brightly that the film would
# bleach a paler colour.
PALETTES = {
    3: {"glow": (0.25, 0.55, 1.0), "shaft": (0.2, 0.5, 1.0), "core": (0.85, 0.93, 1.0), "deep": (0.008, 0.02, 0.07), "tint": (0.03, 0.12, 0.42),
        "metal": (0.72, 0.8, 0.95), "eye": (0.10, 0.38, 1.0), "rank": "B"},
    4: {"glow": (0.62, 0.3, 1.0), "shaft": (0.6, 0.25, 1.0), "core": (0.95, 0.86, 1.0), "deep": (0.03, 0.008, 0.07), "tint": (0.2, 0.05, 0.45),
        "metal": (0.85, 0.7, 1.0), "eye": (0.40, 0.12, 1.0), "rank": "A"},
    5: {"glow": (1.0, 0.6, 0.14), "shaft": (1.0, 0.46, 0.12), "core": (1.0, 0.95, 0.8), "deep": (0.05, 0.025, 0.006), "tint": (0.42, 0.18, 0.02),
        "metal": (1.0, 0.76, 0.33), "eye": (1.0, 0.56, 0.03), "rank": "S"},
}

# How loud each rarity is; every beat exists at every rarity.
#   burst, encore  pieces of confetti at the landing and at the rank hit
#   embers         sparks that rise after the landing
#   back           the light behind the card once it lands
#   holo           how strongly the face shimmers
#   power          the light of the show after the first and the second blink
#   eyes           the glow of the cat's eyes after each blink
#   past, shake    how far the card overshoots as it lands, and the camera shake
#   knock          what the rank hit does to the card: pushed back, tipped back
#                  (degrees), and the camera shake
#   stamp          what the rank hit adds to the light behind and to the rims
#   rest           after the rank hit: how brightly the card's rim (0 to 1) and
#                  the letter go on shining
#   breathe, turn  after the rank hit: how much the light swells, and how fast
#                  the beams turn (radians a second)
TIERS = {
    3: {"burst": 45, "encore": 0, "embers": 14, "back": 0.55, "holo": 0.55, "power": (1.0, 1.1), "eyes": (2.8, 3),
        "past": 0.28, "shake": 0.05, "knock": (0.06, 2, 0), "stamp": (0, 0), "rest": (0, 0.6), "breathe": 0.0, "turn": 0.09},
    4: {"burst": 110, "encore": 0, "embers": 24, "back": 1.00, "holo": 0.8, "power": (1.5, 1.7), "eyes": (3.6, 4),
        "past": 0.34, "shake": 0.07, "knock": (0.12, 4, 0.03), "stamp": (1200, 200), "rest": (0.025, 0.9), "breathe": 0.06, "turn": 0.14},
    5: {"burst": 160, "encore": 60, "embers": 40, "back": 1.50, "holo": 1.0, "power": (1.5, 2.6), "eyes": (3.6, 7),
        "past": 0.42, "shake": 0.10, "knock": (0.24, 7, 0.06), "stamp": (3500, 500), "rest": (0.06, 1.2), "breathe": 0.12, "turn": 0.24},
}
# Seen before the blinks, so the same at every rarity: the crumbs of foil that
# fly as it tears, and the light the card gives off in the pack.
SCRAPS = 34
CORE_POWER = 160

# The light of the show is this pale blue while the pack is closed.
NEUTRAL = (0.8, 0.85, 1.0)
GOLD = (1.0, 0.68, 0.24)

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


def lerp3(a, b, t):
    return tuple(lerp(x, y, t) for x, y in zip(a, b))


def show_color(rarity, s, key="glow"):
    """The colour of the show's light. The same at every rarity until the first
    blink, and at 4 and 5 stars until the second."""
    color = lerp3(NEUTRAL, PALETTES[3][key], smooth(progress(s, TUGS[0][0], TEAR)))
    if rarity >= 4:
        color = lerp3(color, PALETTES[4][key], smooth(progress(s, BLINKS[0], BLINKS[0] + BLINK_BLEND)))
    if rarity == 5:
        color = lerp3(color, PALETTES[5][key], smooth(progress(s, BLINKS[1], BLINKS[1] + BLINK_BLEND)))
    return color


def hot_color(rarity, s):
    """The show's colour, paler, for the card's shining rim."""
    return lerp3(show_color(rarity, s), show_color(rarity, s, "core"), 0.25)


def show_power(rarity, s):
    """How strong the show's light is, against its strength before the first
    blink. It steps up after each blink, and a blink that changes the colour
    kicks it higher for a moment."""
    level, kick = 1.0, 1.0
    for i, (blink, power) in enumerate(zip(BLINKS, TIERS[rarity]["power"])):
        blend = smooth(progress(s, blink, blink + BLINK_BLEND))
        level = lerp(level, power, blend)
        if rarity > 3 + i:
            kick *= 1 + 0.8 * blend * math.exp(-max(0.0, s - blink - BLINK_BLEND) / 0.10)
    return level * kick


def breath(s, low):
    """The show's light sinking to low just before the card snaps round."""
    return lerp(1.0, low, ease_out_cubic(progress(s, *BREATH)))


def since_rank(rarity, s, decay):
    """1 as the rank letter hits, fading over decay seconds; 0 before it."""
    t = s - RANK_AT[rarity]
    return math.exp(-t / decay) if t >= -1e-6 else 0.0


def swell(rarity, s):
    """The slow breathing of the light after the rank hit."""
    return 1 + TIERS[rarity]["breathe"] * math.sin(2 * math.pi * max(0.0, s - RANK_AT[rarity] - 0.3) / 1.2)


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


def key_hidden(obj, *keys):
    """Keys whether obj renders, from (frame, hidden) pairs."""
    for frame, hidden in keys:
        obj.hide_render = hidden
        obj.keyframe_insert("hide_render", frame=frame)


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


def bezier(a, b, c, steps=16):
    """A quadratic curve from a to c, bending toward b."""
    return [tuple((1 - t) ** 2 * p + 2 * t * (1 - t) * q + t * t * r for p, q, r in zip(a, b, c))
            for t in (k / steps for k in range(steps + 1))]


def stroke(path, start, end):
    """The outline of a stroke along path, its half width going from start to end."""
    left, right = [], []
    for i, (x, z) in enumerate(path):
        ax, az = path[max(0, i - 1)]
        bx, bz = path[min(len(path) - 1, i + 1)]
        length = math.hypot(bx - ax, bz - az)
        nx, nz = -(bz - az) / length, (bx - ax) / length
        w = start + (end - start) * i / (len(path) - 1)
        left.append((x + nx * w, z + nz * w))
        right.append((x - nx * w, z - nz * w))
    return left + right[::-1]


def almond(cx, cz, half_width, height, tilt, steps=24):
    """An eye: a taller upper lid, a flatter lower one, the outer corner raised by tilt."""
    upper = [(-half_width + 2 * half_width * k / steps, height * (1 - (2 * k / steps - 1) ** 2)) for k in range(steps + 1)]
    points = upper + [(x, -0.8 * z) for x, z in reversed(upper[1:-1])]
    cos, sin = math.cos(tilt), math.sin(tilt)
    return [(cx + x * cos - z * sin, cz + x * sin + z * cos) for x, z in points]


EYE_Z = -0.02  # height of the cat's eyes in the drawing


def cat_face_emblem(size):
    """The emblem: a cat's face from the front. Returns (name, ink, loop) pieces from the
    bottom layer to the top. ink is "gold", "none" (foil shows through) or "eye"."""
    def mirror(points):
        return [(-x, z) for x, z in points]

    half = []
    for a, b, c in (((0, 0.50), (0.20, 0.50), (0.34, 0.44)),        # crown
                    ((0.34, 0.44), (0.54, 0.74), (0.80, 0.98)),     # inner edge of the ear
                    ((0.80, 0.98), (0.87, 0.56), (0.89, 0.20)),     # outer edge of the ear
                    ((0.89, 0.20), (0.93, -0.20), (0.74, -0.48)),   # cheek
                    ((0.74, -0.48), (0.46, -0.78), (0, -0.78))):    # chin
        half += bezier(a, b, c)[1 if half else 0:]
    pieces = [("Head", "gold", half + mirror(half[-2:0:-1]))]

    def both(name, ink, loop):
        pieces.append((f"{name}R", ink, loop))
        pieces.append((f"{name}L", ink, mirror(loop)))

    whiskers = [bezier((0.60, -0.24), (0.95, -0.16), (1.32, -0.13)),
                bezier((0.58, -0.36), (0.95, -0.38), (1.30, -0.46))]
    # A gap in the cheek either side of each whisker, so it shows on the gold too.
    for i, path in enumerate(whiskers):
        both(f"WhiskerGap{i}", "none", stroke(path, 0.05, 0.05))
    for i, path in enumerate(whiskers):
        both(f"Whisker{i}", "gold", stroke(path, 0.024, 0.012))
    both("Ear", "none", [(0.50, 0.50), (0.72, 0.76), (0.755, 0.40)])
    both("Mouth", "none", stroke(bezier((0, -0.37), (0.03, -0.56), (0.25, -0.50)), 0.026, 0.018))
    pieces.append(("Nose", "none", [(-0.115, -0.275), (-0.05, -0.255), (0.05, -0.255), (0.115, -0.275),
                                    (0.02, -0.385), (-0.02, -0.385)]))
    # A dark rim, so a gold-lit eye still stands out from the gold face.
    both("EyeRim", "none", almond(0.42, EYE_Z, 0.29, 0.21, math.radians(14)))
    both("Eye", "eye", almond(0.42, EYE_Z, 0.25, 0.17, math.radians(14)))
    slit = [(0.42 + side * 0.045 * math.sin(math.pi * k / 16), -0.17 + 0.31 * k / 16)
            for side, steps in ((1, range(17)), (-1, range(15, 0, -1))) for k in steps]
    both("Pupil", "gold", slit)
    return [(name, ink, [(x * size, z * size) for x, z in loop]) for name, ink, loop in pieces]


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


def card_mesh(name):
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
    obj = make_mesh(name, verts, faces)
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


def eye_nodes(nodes, links, bsdf, eyes):
    """Lights the eyes of a stamped cat, eyes being where they are. The nodes
    Eyes and EyeColor hold how bright they are and their colour."""
    strength = nodes.new("ShaderNodeValue")
    strength.name = "Eyes"
    color = nodes.new("ShaderNodeRGB")
    color.name = "EyeColor"
    links.new(color.outputs[0], bsdf.inputs["Emission Color"])
    links.new(math_node(nodes, links, "MULTIPLY", eyes, strength.outputs[0]), bsdf.inputs["Emission Strength"])


def animate_eyes(material, rarity, strength_at):
    nodes = material.node_tree.nodes
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        key_value(nodes["Eyes"].outputs[0], frame, strength_at(s))
        key_value(nodes["EyeColor"].outputs[0], frame, (*show_color(rarity, s, "eye"), 1))


def back_material(emblem):
    """Midnight back: the cat's face in a fine sunburst of gold rays and a
    metal frame. The eyes light up, and shut under a gold lid. The same at every
    rarity, so the back gives nothing away."""
    material, nodes, links = node_material("Back")
    output = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")

    def m(operation, a=None, b=None):
        return math_node(nodes, links, operation, a, b)

    coords = nodes.new("ShaderNodeTexCoord")
    uv_sep = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coords.outputs["UV"], uv_sep.inputs[0])
    x = m("MULTIPLY", m("SUBTRACT", uv_sep.outputs["X"], 0.5), CARD_W)
    z = m("MULTIPLY", m("SUBTRACT", uv_sep.outputs["Y"], 0.5), CARD_H)
    ray = m("FRACT", m("MULTIPLY", m("ARCTAN2", z, x), 48 / (2 * math.pi)))
    lines = map_range(nodes, links, m("ABSOLUTE", m("SUBTRACT", ray, 0.5)), 0.43, 0.5)
    # The rays leave room for the cat.
    radius = m("SQRT", m("ADD", m("MULTIPLY", x, x), m("MULTIPLY", z, z)))
    lines = m("MULTIPLY", lines, map_range(nodes, links, radius, 0.95, 1.25))
    frame = card_frame_mask(nodes, links, uv_sep, ((0.1, 0.022), (0.17, 0.006)))
    metal = m("MAXIMUM", m("MULTIPLY", lines, 0.8), frame)

    stamp, eyes = print_mask(nodes, links, coords.outputs["UV"], emblem)
    # Lid is how far the lids stand open either side of the middle of the eye.
    lid = nodes.new("ShaderNodeValue")
    lid.name = "Lid"
    off = m("ABSOLUTE", m("SUBTRACT", m("DIVIDE", m("SUBTRACT", z, BACK_CAT_Z), BACK_CAT_SCALE), EYE_Z))
    shut = map_range(nodes, links, m("SUBTRACT", off, lid.outputs[0]), -0.015, 0.015)
    stamp = m("MAXIMUM", stamp, m("MULTIPLY", eyes, shut))
    eye_nodes(nodes, links, bsdf, m("MULTIPLY", eyes, m("SUBTRACT", 1.0, shut)))

    metal = m("MAXIMUM", metal, stamp)
    links.new(mix_rgb(nodes, links, metal, (0.006, 0.01, 0.03), GOLD), bsdf.inputs["Base Color"])
    links.new(map_range(nodes, links, metal, 0, 1, 0.3, 1.0, False), bsdf.inputs["Metallic"])
    bsdf.inputs["Roughness"].default_value = 0.25
    # A satin coat: a mirror coat flashes the softboxes white as the card turns.
    bsdf.inputs["Coat Weight"].default_value = 0.4
    bsdf.inputs["Coat Roughness"].default_value = 0.2
    links.new(bsdf.outputs[0], output.inputs["Surface"])
    return material


# How far the lids stand open, frame by frame around the shut one.
LID_OPEN = 0.20
LID = {-2: 0.10, -1: 0.02, 0: 0.02, 1: 0.08, 2: 0.18}


def blink_frame(s):
    """Frames from the nearest blink's shut frame."""
    return min((round((s - blink) * FPS) for blink in BLINKS), key=abs)


def lid_at(s):
    return LID.get(blink_frame(s), LID_OPEN)


def card_eyes(rarity, s):
    """How bright the eyes on the card's back are: out while they are shut, and
    open again in the new colour."""
    if blink_frame(s) in (-1, 0):
        return 0.0
    level = 2 + 0.5 * smooth(progress(s, SLIDE_START, SPIN[0])) + 0.5 * smooth(progress(s, SPIN[1] - 0.1, SPIN[1] + 0.1))
    for blink, after in zip(BLINKS, TIERS[rarity]["eyes"]):
        if s > blink:
            level = after
    return level


def flip_frame():
    """The first frame of the snap on which the card shows its face."""
    return next(f for f in ALL_FRAMES if seconds_at(f) >= SNAP_START and card_spin(seconds_at(f)) >= 3.5 * math.pi)


def build_card(scene, rarity, palette, tier, emblem):
    """The card and all that is on it. Until it snaps round to its face the
    whole card is a blank with the back on both sides, and nothing of the real
    face is rendered."""
    card = link(scene, card_mesh("Card"))
    back = back_material(emblem)
    card.data.materials.append(face_material(rarity, palette, tier))
    card.data.materials.append(back)
    card.data.materials.append(metal_material("Edge", palette["metal"], 0.25))
    animate_eyes(back, rarity, lambda s: card_eyes(rarity, s))
    lid = back.node_tree.nodes["Lid"].outputs[0]
    for frame in ALL_FRAMES:
        key_value(lid, frame, lid_at(seconds_at(frame)))

    gold = metal_material("Gold", palette["metal"], 0.2, palette["glow"], 0.6)
    # The stars glow warm at every rarity, so they read on any face.
    star_gold = metal_material("StarGold", (1.0, 0.8, 0.35), 0.15, (1.0, 0.55, 0.06), 0.9)
    face_y = -CARD_T / 2

    # Text extrudes both ways from its plane, so it sits a full depth out
    # from the face; otherwise it would poke through the back.
    # It has a metal of its own, which glows as it hits.
    rank_gold = metal_material("RankGold", palette["metal"], 0.2, palette["glow"], 0.6)
    rank = link(scene, text_object("Rank", palette["rank"], 1.6, 0.004, rank_gold))
    rank.data.shear = 0.18
    rank.parent = card
    glow = rank_gold.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
    rest = tier["rest"][1]
    for frame in frames_between(RANK_AT[rarity] - 0.1, TOTAL_SECONDS):
        location, scale = rank_pose(rarity, seconds_at(frame))
        rank.location = Vector((0, face_y - 0.0065, RANK_Z)) + location
        rank.scale = (scale, scale, scale)
        rank.keyframe_insert("location", frame=frame)
        rank.keyframe_insert("scale", frame=frame)
        key_value(glow, frame, rest + (5 - rest) * since_rank(rarity, seconds_at(frame), 0.25))
    set_linear(rank)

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

    flip = flip_frame()
    for part in [card] + list(card.children):
        key_hidden(part, (1, True), (frame_at(RANK_AT[rarity]) - 2 if part is rank else flip, False))
    blank = link(scene, card_mesh("Blank"))
    blank.parent = card
    for material in (back, back, metal_material("BlankEdge", GOLD, 0.25)):
        blank.data.materials.append(material)
    key_hidden(blank, (1, False), (flip, True))

    flex_card(scene, card)
    build_core(scene, card, rarity)
    return card


def rank_pose(rarity, s):
    """The rank letter being stamped on: where it is from its place on the card,
    and its size. It drops in from the camera's side and from above, clear of
    the label, which the bot draws over everything, and squashes as it hits."""
    hit = RANK_AT[rarity]
    if s < hit - 1e-6:
        left = 1 - progress(s, hit - 0.10, hit) ** 2
        return Vector((0, -0.6, 0.38)) * left, lerp(1.0, 1.6, left)
    return Vector((0, 0, 0)), lerp(0.94, 1.0, progress(s, hit, hit + 2 / FPS))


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
    """Draws what is stamped on the pack and on the card's back: printed, it
    bends with what carries it. Red is gold stamping, green the opening of the
    cat's eyes around the pupils, black the bare foil."""
    paths = []
    for name, width, height, scale, origin in (("cat-pack", PACK_W, PACK_H, 0.68, 0.23),
                                               ("cat-card", CARD_W, CARD_H, BACK_CAT_SCALE, BACK_CAT_Z)):
        path = os.path.join(folder, f"{name}.png")
        paths.append(path)
        if os.path.exists(path):
            continue
        scene = bpy.data.scenes.new(f"{PREFIX}Print")
        scene.render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = 16
        scene.view_settings.view_transform = "Raw"
        scene.render.resolution_x, scene.render.resolution_y = round(width * 400), round(height * 400)
        inks = {}
        for ink, color in (("gold", (1, 0, 0, 1)), ("none", (0, 0, 0, 1)), ("eye", (0, 1, 0, 1))):
            inks[ink], nodes, links = node_material(f"Ink{ink}")
            emission = nodes.new("ShaderNodeEmission")
            emission.inputs["Color"].default_value = color
            links.new(emission.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
        for k, (piece, ink, loop) in enumerate(cat_face_emblem(scale)):
            shape = link(scene, flat_shape(f"Print{piece}", [loop], 0.002, inks[ink]))
            # Each piece lies a little nearer the camera than the last, and covers it.
            shape.location = (0, -0.01 * k, origin)
        if name == "cat-pack":
            title = link(scene, text_object("PrintTitle", "WISH", 0.42, 0.001, inks["gold"]))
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
    """Where a printed image has gold stamping, and where the cat's eyes are,
    at the given coordinates."""
    image = nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(path, check_existing=True)
    image.image.colorspace_settings.name = "Non-Color"
    image.extension = "CLIP"
    links.new(vector, image.inputs["Vector"])
    channels = nodes.new("ShaderNodeSeparateColor")
    links.new(image.outputs["Color"], channels.inputs[0])
    return channels.outputs["Red"], channels.outputs["Green"]


def foil_material(pack_print):
    """Printed metal foil: midnight blue with a holographic sunburst, gold
    stamping, a cat whose eyes can light up, crimped seals with a zigzag cut, bare silver inside, and a pale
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
    stamped, eyes = print_mask(nodes, links, coords.outputs["UV"], pack_print)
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
    window = m("MULTIPLY", map_range(nodes, links, radius, 0.80, 1.05), map_range(nodes, links, m("ABSOLUTE", z), PACK_H / 2 - SEAL - 0.22, PACK_H / 2 - SEAL - 0.28))
    base = mix_rgb(nodes, links, m("MULTIPLY", m("ADD", m("MULTIPLY", ray, 0.42), 0.12), window), (0.07, 0.12, 0.36), rainbow.outputs[0])
    base = mix_rgb(nodes, links, gold, base, (1.0, 0.7, 0.27))
    base = mix_rgb(nodes, links, geometry.outputs["Backfacing"], base, (0.86, 0.87, 0.9))

    eye_nodes(nodes, links, bsdf, m("MULTIPLY", eyes, m("SUBTRACT", 1.0, geometry.outputs["Backfacing"])))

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


def pack_eyes(s):
    """How bright the cat's eyes on the pack are: they light up just before the
    first tug, and go out as the foil crumples."""
    return 5 * smooth(progress(s, 1.35, 1.50)) * (1 - smooth(progress(s, 1.80, 2.00)))


def build_pack(scene, rarity, foil, pack_print):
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
    material = foil_material(pack_print)
    animate_eyes(material, rarity, pack_eyes)
    mesh.materials.append(material)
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
    key_hidden(pack, (1, False), (frame_at(PACK_GONE) - 1, False), (frame_at(PACK_GONE), True))
    return pack


def core_strength(rarity, s):
    """How brightly the card's rim shines, 0 to 1 and over after the blinks: it
    wakes inside the closed pack, where no one can see it, blazes as the foil
    opens, settles before the card turns, and goes out while it whips round. It
    flares as the card lands and as the rank letter hits, and stays lit after
    that at 4 and 5 stars."""
    wake = smooth(progress(s, TREMBLE_START, TUGS[0][1]))
    surge = 1 + 0.5 * math.sin(math.pi * progress(s, TUGS[1][0], SLIDE_START + 0.1))
    flicker = 1 - 0.1 * (0.5 + 0.5 * math.sin(s * 47)) * (1 - progress(s, TEAR, SLIDE_START))
    settled = lerp(wake * surge * flicker / 1.5, 0.14, smooth(progress(s, SLIDE_START + 0.1, SPIN[0])))
    # Out while the card whips round, or its blur would look like a slab.
    settled *= 1 - smooth(progress(s, 2.90, 2.97)) * (1 - smooth(progress(s, 3.30, 3.38)))
    shine = settled * show_power(rarity, s) * breath(s, 0.25) * (1 - smooth(progress(s, SNAP_START - 0.03, SNAP_START + 0.05)))
    # From the frame after the landing: the blur of the last bit of the turn
    # would smear it over the whole face.
    flare = TIERS[rarity]["back"] * math.exp(-(s - LAND) / 0.10) if s > LAND + 0.5 / FPS else 0.0
    flare += TIERS[rarity]["stamp"][0] / 5000 * since_rank(rarity, s, 0.12)
    rest = TIERS[rarity]["rest"][0] * smooth(progress(s, RANK_AT[rarity], RANK_AT[rarity] + 0.3)) * swell(rarity, s)
    return shine + flare + rest


def build_core(scene, card, rarity):
    """The light in the pack: a band around the card's rim. The foil is opaque,
    so it is seen only where the foil has torn."""
    outline = rounded_rect(CARD_W + 0.012, CARD_H + 0.012, CARD_RADIUS)
    n = len(outline)
    verts = [(x, -0.016, z) for x, z in outline] + [(x, 0.016, z) for x, z in outline]
    band = link(scene, make_mesh("Core", verts, [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]))
    material, nodes, links = node_material("Core")
    emission = nodes.new("ShaderNodeEmission")
    lit = nodes.new("ShaderNodeMixShader")
    links.new(nodes.new("ShaderNodeBsdfTransparent").outputs[0], lit.inputs[1])
    links.new(emission.outputs[0], lit.inputs[2])
    links.new(lit.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    band.data.materials.append(material)
    band.parent = card
    band.modifiers.new("Flex", "LATTICE").object = bpy.data.objects[f"{PREFIX}Flex"]
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        strength = core_strength(rarity, s)
        key_value(emission.inputs["Strength"], frame, CORE_POWER * strength)
        key_value(emission.inputs["Color"], frame, (*hot_color(rarity, s), 1))
        # An unlit band is clear, not hidden: Cycles blurs an object that comes
        # back out of hiding from wherever it last rendered.
        key_value(lit.inputs["Fac"], frame, clamp01(strength / 0.01))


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


def on_card(point, margin, box=(-CARD_W / 2, -CARD_H / 2, CARD_W / 2, CARD_H / 2)):
    """Whether point is between the camera and the landed card, over the box on
    it (left, bottom, right, top, from the card's centre) or within margin."""
    if point.y > CARD_REST.y + 0.3:
        return False
    near = (CARD_REST.y - CAMERA_HOLD.y) / (point.y - CAMERA_HOLD.y)
    x = point.x * near - CARD_REST.x
    z = CAMERA_HOLD.z + (point.z - CAMERA_HOLD.z) * near - CARD_REST.z
    return box[0] - margin < x < box[2] + margin and box[1] - margin < z < box[3] + margin


def throw(scene, piece, start, life, path, spin, turn):
    """Keys a scrap that shows only while it flies."""
    piece.rotation_mode = "XYZ"

    def pose(s):
        t = max(0.0, s - start)
        return path(t), Euler([a + b * t for a, b in zip(turn, spin)]), None

    bake(piece, frames_between(start - 0.05, start + life), pose)
    key_hidden(piece, (1, True), (frame_at(start), False), (min(LAST_FRAME, frame_at(start + life)), start + life < TOTAL_SECONDS))


def build_scraps(scene, seed):
    """Crumbs of foil that break off as the tear runs, lit by what comes out
    of the slit."""
    rng = random.Random(seed)
    silver = metal_material("Scrap", (0.9, 0.9, 0.93), 0.25)
    blue = metal_material("ScrapPrint", (0.1, 0.16, 0.42), 0.22)
    for i in range(SCRAPS):
        piece = link(scene, scrap(f"Scrap{i}", rng.uniform(0.012, 0.038), rng, silver if i % 3 else blue))
        first, last, _ = TUGS[0 if i % 4 == 0 else 1]
        start = rng.uniform(first + 0.02, last)
        z = max(-PACK_H / 2, min(PACK_H / 2, front_z(start)))
        origin = pack_matrix(start) @ Vector((tear_x(z), rng.uniform(-0.1, 0.05), z))
        velocity = Vector((rng.uniform(0.6, 5.0), rng.uniform(-4.0, 0.6), rng.uniform(-1.5, 4.5)))
        drag, sway, phase = rng.uniform(3.0, 6.0), rng.uniform(0.04, 0.14), rng.uniform(0, 6.3)
        throw(scene, piece, start, 2.2, lambda t, o=origin, v=velocity, d=drag, w=sway, p=phase: flutter(o, v, d, w, p, t),
              [rng.uniform(-16, 16) for _ in range(3)], [rng.uniform(0, 6.3) for _ in range(3)])


def build_confetti(scene, palette, name, count, begin, seed):
    """Metal confetti blown out from behind the card at begin; it hangs in the
    light and flutters down."""
    rng = random.Random(seed)
    warm = tuple(lerp(a, b, 0.35) for a, b in zip(palette["metal"], palette["glow"]))
    mats = [metal_material(f"{name}0", warm, 0.18), metal_material(f"{name}1", palette["metal"], 0.12),
            metal_material(f"{name}2", tuple(lerp(a, b, 0.5) for a, b in zip(palette["glow"], palette["core"])), 0.2)]
    for i in range(count):
        piece = link(scene, scrap(f"{name}{i}", rng.uniform(0.02, 0.055), rng, mats[i % 3]))
        angle = rng.uniform(0, 2 * math.pi)
        origin = CARD_REST + Vector((math.cos(angle) * CARD_W * 0.35, rng.uniform(0.2, 0.6), math.sin(angle) * CARD_H * 0.35))
        speed = rng.uniform(4.0, 16.0)
        velocity = Vector((math.cos(angle) * speed, rng.uniform(-7.0, 5.0), math.sin(angle) * speed * 1.2 + 2.5))
        drag, sway, phase = rng.uniform(4.0, 9.0), rng.uniform(0.05, 0.2), rng.uniform(0, 6.3)
        start = begin + rng.uniform(0, 0.05)
        # A speck over the label would read as a tone mark or a dot.
        for frame in frames_between(max(start, LABEL_IN[1]), TOTAL_SECONDS):
            if on_card(flutter(origin, velocity, drag, sway, phase, max(0.0, seconds_at(frame) - start)), 0.12, LABEL_BOX):
                velocity.y = abs(velocity.y) + 1.5
                break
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
        # Nothing may drift over the landed card: a speck beside the label would
        # read as a tone mark or a dot. The near embers rise either side of the
        # card and the rest behind it.
        if after and y < -3:
            y += 1.5
            near = (CARD_REST.y - CAMERA_HOLD.y) / (y - CAMERA_HOLD.y)
            x = math.copysign(CARD_W / 2 + 0.12 + 0.15 * near + 0.16 * abs(x), x) / near
        elif after:
            y = lerp(0.3, 3.5, (y + 3) / 6.5)

        def drift(s, x=x, y=y, z0=z0, rise=rise, sway=sway, phase=phase, start=start):
            t = s - start
            return Vector((x + 0.15 * math.sin(t * sway + phase), y, z0 + rise * t))

        crosses = not after and any(on_card(drift(seconds_at(f)), 0.1) for f in range(frame_at(LAND), LAST_FRAME + 1))

        def pose(s, drift=drift, phase=phase, start=start, after=after, crosses=crosses):
            t = s - start
            if t < 0:
                return drift(start), None, 0.0001
            twinkle = 0.75 + 0.25 * math.sin(t * 5 + phase)
            fade = smooth(clamp01(t / 0.4)) if after else 1.0
            if crosses:
                # The flash of the landing hides it going out.
                fade = 1 - smooth(progress(s, LAND - 0.1, LAND + 0.05))
            return drift(s), None, max(0.0001, twinkle * fade)

        bake(mote, frames_between(start - 0.05, TOTAL_SECONDS) if after else ALL_FRAMES, pose)
        if after:
            # Even too small to see, it would shift the noise of the render and
            # so tell the rarities apart.
            key_hidden(mote, (1, True), (frame_at(start), False))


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
    scatter.inputs["Anisotropy"].default_value = 0.35
    links.new(scatter.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Volume"])
    haze.data.materials.append(material)
    # Nothing shines in it until the pack tears, and it is slow to render. It
    # thickens slowly, since it dims the wall behind.
    first = frame_at(TUGS[0][0]) - 1
    key_hidden(haze, (1, True), (first, False))
    for frame in range(first, frame_at(TEAR) + 1):
        key_value(scatter.inputs["Density"], frame, 0.035 * smooth(progress(seconds_at(frame), seconds_at(first), TEAR)))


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


def build_blades(scene):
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
    blades.visible_camera = False
    blades.visible_glossy = False
    blades.data.materials.append(plain_material("Blades", (0.0, 0.0, 0.0), 0.9, 1.0, 0.0, 0.0))
    key_hidden(blades, (1, True), (frame_at(SPIN_START), False))
    return blades


def blade_angle(rarity, s):
    """How far the beams have turned: a slow drift, faster after the rank hit."""
    return 0.09 * min(s, RANK_AT[rarity]) + TIERS[rarity]["turn"] * max(0.0, s - RANK_AT[rarity])


def show_light(rarity, s):
    """The energy of the three lights that carry the show: the one behind the
    card, the wash on the wall and the rims. They rise as the card turns, step
    up with each blink, sink in the breath, and burst at the landing and at the
    rank hit."""
    tier = TIERS[rarity]
    charge = smooth(progress(s, *SPIN)) * breath(s, 0.2) * (1 - smooth(progress(s, LAND - 0.05, LAND + 0.15)))
    charge *= show_power(rarity, s)
    reveal = smooth(progress(s, LAND - 0.10, LAND + 0.20))
    hit = math.exp(-(s - LAND) / 0.28) if s >= LAND else smooth(progress(s, LAND - 0.067, LAND))
    stamp = since_rank(rarity, s, 0.25)
    flash = 1200 * charge + (2700 * reveal + 6500 * hit) * tier["back"] + tier["stamp"][0] * stamp
    wash = 700 * charge + (900 * reveal + 3000 * hit) * tier["back"]
    rims = 140 + 350 * charge + (700 * reveal + 500 * hit) * tier["back"] + tier["stamp"][1] * stamp
    if rarity == 5 and s < RANK_AT[5] - 1e-6:
        # A second breath, before the biggest beat.
        dim = 1 - 0.3 * smooth(progress(s, 5.22, 5.32))
        flash, wash, rims = flash * dim, wash * dim, rims * dim
    return flash * swell(rarity, s), wash * swell(rarity, s), rims


def keep_off(lights, name):
    """Makes lights light everything but the object called name."""
    unlit = bpy.data.collections.new(f"{PREFIX}Unlit{name}")
    unlit.objects.link(bpy.data.objects[f"{PREFIX}{name}"])
    unlit.collection_objects[0].light_linking.link_state = "EXCLUDE"
    for obj in lights:
        obj.light_linking.receiver_collection = unlit


def build_lights(scene, rarity):
    """A photographer's set: long softboxes either side that draw the foil's
    folds, one that slides across while the pack waits, one either
    side for what turns, and coloured lights behind that carry the show."""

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
    # Broad and dim, either side: what the pack's face mirrors as it swings back
    # to the front, and what the gold on the card's back mirrors as it turns.
    sides = [light(f"Side{i}", "AREA", (side * 5.2, -0.6, 0.6), 0, (0.86, 0.9, 1.0), (5.0, 6.0)) for i, side in enumerate((-1, 1))]
    rims = [light(f"Rim{i}", "AREA", (side * 3.6, 4.2, 2.6), 0, NEUTRAL, (1.0, 5.0)) for i, side in enumerate((-1, 1))]
    # Washes the wall and floor behind the card.
    wash = light("Wash", "SPOT", (0, 3.0, -2.6), 0, NEUTRAL, (0.4, 0.4), (0, 8, 1.2))
    wash.data.spot_size, wash.data.spot_blend = math.radians(120), 1.0
    pool = light("Pool", "AREA", (0, 4.5, 6.0), 900, (0.45, 0.6, 1.0), (4.0, 1.0), (0, 8, 1.5))
    # The light of the show, behind the card so it draws beams round it and
    # lights the confetti.
    at = CARD_REST + Vector((0, 0, 0.1))
    flash = light("Flash", "SPOT", tuple(at), 0, NEUTRAL, (0.05, 0.05), tuple(at + Vector((0, -1, 0))))
    # Wide, but not so wide that it slips past the blades.
    flash.data.spot_size, flash.data.spot_blend = math.radians(150), 0.35
    # The blades would cut a hard line across the floor; Wash lights it.
    keep_off([flash], "Floor")
    # The card's back would mirror them as hard-edged panes when it turns edge on.
    keep_off(rims, "Blank")
    blades = build_blades(scene)
    blades.location = at
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        energies = show_light(rarity, s)
        for obj, energy, key_name in ((flash, energies[0], "shaft"), (wash, energies[1], "glow"),
                                      (rims[0], energies[2], "glow"), (rims[1], energies[2], "glow")):
            obj.data.energy = energy
            obj.data.color = show_color(rarity, s, key_name)
            obj.data.keyframe_insert("energy", frame=frame)
            obj.data.keyframe_insert("color", frame=frame)
        # They follow the card, or the light would shine through it.
        flash.location.y = card_depth(s) + 1.3
        blades.location.y = card_depth(s) + 0.95
        flash.keyframe_insert("location", index=1, frame=frame)
        blades.keyframe_insert("location", index=1, frame=frame)
        blades.rotation_euler.y = blade_angle(rarity, s)
        blades.keyframe_insert("rotation_euler", index=1, frame=frame)
        # The front lights give way to the light from the tear, then come back
        # up for the card, sink again as the cat stares, and are softer once the
        # card's own light is on.
        dip = smooth(progress(s, TUGS[0][0], TEAR)) * (1 - smooth(progress(s, 2.60, 3.10)))
        dip = max(dip, 1.5 * smooth(progress(s, 3.20, BLINKS[0])) * (1 - smooth(progress(s, SNAP_START, LAND))))
        reveal = smooth(progress(s, LAND - 0.10, LAND + 0.20))
        for obj, energy in ((key, 420), (fill, 200), (top, 260), (front, 360)):
            obj.data.energy = energy * (1 - 0.45 * dip) * lerp(1.0, 0.3 if obj is front else 0.7, reveal)
            obj.data.keyframe_insert("energy", frame=frame)
        # The left one alone for the pack, both for the card's turn and its snap.
        pack_side = smooth(progress(s, 0.75, 0.95)) * (1 - smooth(progress(s, 1.15, 1.30)))
        card_side = smooth(progress(s, 2.92, 3.02)) * (1 - smooth(progress(s, 3.28, 3.38)))
        card_side += smooth(progress(s, 4.10, 4.17)) * (1 - smooth(progress(s, 4.24, 4.30)))
        for obj, level in zip(sides, (pack_side + card_side, card_side)):
            obj.data.energy = 260 * level
            obj.data.keyframe_insert("energy", frame=frame)
        # Colder light on the wall gives way to the rarity's.
        pool.data.energy = 900 * (1 - 0.85 * smooth(progress(s, TUGS[0][0], LAND)))
        pool.data.keyframe_insert("energy", frame=frame)
        glint.location.x = lerp(-7.0, 7.0, smooth(progress(s, 0.1, 1.15)))
        glint.keyframe_insert("location", index=0, frame=frame)
        glint.data.energy = 320 * (1 - smooth(progress(s, 1.0, 1.3)))
        glint.data.keyframe_insert("energy", frame=frame)
    for obj in (glint, blades, flash):
        set_linear(obj)


# --- motion ---------------------------------------------------------------


def shake(s, start, length, amplitude, rate):
    p = progress(s, start, start + length)
    if p <= 0 or p >= 1:
        return Vector((0, 0, 0))
    decay = (1 - p) ** 2 * amplitude
    return Vector((decay * math.sin(s * rate), 0, decay * math.sin(s * rate * 1.37 + 1.1)))


def card_spin(s):
    """The card's turn about its upright axis: it lies back to front in the
    pack, winds back a little, turns once, stares back to the camera, recoils,
    and snaps half a turn to rest face on with a last swing past."""
    wind = -math.radians(24) * smooth(progress(s, CARD_CLEAR - 0.1, SPIN_START + 0.1))
    if s < SPIN[0]:
        return math.pi + wind
    if s < SNAP_START:
        recoil = -math.radians(8) * smooth(progress(s, *BREATH))
        return lerp(math.pi + wind, 3 * math.pi, smooth(progress(s, *SPIN))) + recoil
    if s < LAND:
        return lerp(3 * math.pi - math.radians(8), 4 * math.pi, progress(s, SNAP_START, LAND) ** 1.7)
    t = s - LAND
    return 4 * math.pi + math.radians(5) * math.exp(-t / 0.22) * math.sin(2 * math.pi * t / 0.7)


def card_bend(s):
    """How far the card bows out of flat, in Blender units at its sides. Flat
    from the landing on, since the label is drawn flat."""
    bend = 0.05 * math.sin(math.pi * progress(s, SLIDE_START, CARD_CLEAR))
    for start, end, whip in ((SPIN_START, SPIN[1], 0.11), (SNAP_START, LAND, 0.07)):
        p = progress(s, start, end)
        bend -= whip * math.sin(math.pi * p ** 0.7) * (1 - p) ** 0.5
    return bend


# When the card leaves the place where the pack let go of it.
LEAP = (SPIN_START + 0.04, SPIN[1])


def card_place(s):
    """Where the card is once the pack is torn, without the give of its landing
    and of the rank hit: it hangs, comes forward as it turns, creeps closer as it
    stares, recoils, and drives at the camera."""
    glide = ease_out_quart(progress(s, *LEAP))
    place = card_hold(s).lerp(Vector((CARD_REST.x, 0.2, CARD_REST.z)), glide)
    place.z += 0.25 * math.sin(math.pi * glide) * (1 - glide)
    place.y -= 0.15 * progress(s, SPIN[1], BREATH[0])
    place.y += 0.30 * smooth(progress(s, *BREATH))
    place.y -= 0.95 * progress(s, SNAP_START, LAND) ** 2.4
    return place


def card_depth(s):
    """How far back the card is; the light behind it and the focus follow."""
    return card_place(s).y


def card_matrix(s, rarity=3):
    """Where the card is. Inside the pack it rides the pack's matrix, back to
    the camera; after the tear it hangs while the pack is dragged off it, then
    goes through card_place, lands with its weight behind it, and gives as the
    rank letter hits it. Only the landing and the hit depend on the rarity, and
    the foil is gone by then, so the simulation leaves it out."""
    if s < TEAR:
        return pack_matrix(s) @ Matrix.Rotation(math.pi, 4, "Z")
    tier = TIERS[rarity]
    location = card_place(s)
    p = progress(s, *LEAP)
    tilt = 0.4 * math.sin(math.pi * p) * (1 - p)
    roll = math.radians(9) * math.sin(2 * math.pi * p) * (1 - p)
    # Pulled askew by the foil, and back.
    roll += 0.22 * card_drag(s)
    # Its momentum carries it a little past, toward the camera, and back.
    t = max(0.0, s - LAND)
    past = math.exp(-t / 0.16) * math.sin(2 * math.pi * t / 0.62)
    location.y -= tier["past"] * past
    tilt -= 0.07 * past
    # The rank letter knocks it away from the camera, its top edge first.
    push, tip, _ = tier["knock"]
    knock = since_rank(rarity, s, 0.12) * math.sin(2 * math.pi * (s - RANK_AT[rarity]) / 0.5)
    location.y += push * knock
    tilt -= math.radians(tip) * knock
    idle = smooth(progress(s, LAND + 0.1, LAND + 0.9))
    spin = card_spin(s)
    if idle > 0:
        location.z += idle * 0.035 * math.sin(t * 1.9)
        tilt += idle * 0.05 * math.sin(t * 1.3 + 0.4)
        spin += idle * 0.14 * math.sin(t * 0.95)
    rotation = Matrix.Rotation(roll, 4, "Y") @ Matrix.Rotation(spin, 4, "Z") @ Matrix.Rotation(tilt, 4, "X")
    return Matrix.Translation(location) @ rotation


def animate_card(card, rarity):
    bake_matrix(card, ALL_FRAMES, lambda s: card_matrix(s, rarity))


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


def animate_camera(scene, rarity):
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

    tier = TIERS[rarity]

    def camera_at(s):
        # A slow push in, a lean toward the tear, then in again for the card.
        y = lerp(CAMERA_START.y, -9.7, smooth(progress(s, 0.0, 1.5)))
        y = lerp(y, CAMERA_HOLD.y, smooth(progress(s, 2.8, LAND)))
        x = 0.5 * smooth(progress(s, 1.35, 1.95)) * (1 - smooth(progress(s, 2.2, 2.85)))
        z = lerp(CAMERA_START.z, CAMERA_HOLD.z, smooth(progress(s, 0.0, LAND)))
        location = Vector((x, y, z))
        location += shake(s, TUGS[0][0], 0.3, 0.03, 66) + shake(s, TUGS[1][1] - 0.05, 0.4, 0.06, 66)
        location += shake(s, LAND, 0.5, tier["shake"], 64) + shake(s, RANK_AT[rarity], 0.3, tier["knock"][2], 64)
        location += Vector((0.05 * math.sin(s * 0.7), 0, 0.03 * math.sin(s * 0.9)))
        return location

    bake(camera, ALL_FRAMES, lambda s: (camera_at(s), Euler((math.pi / 2, 0, 0)), None))
    # Focus follows the pack, then the card.
    for frame in ALL_FRAMES:
        s = seconds_at(frame)
        data.dof.focus_distance = (PACK_Y if s < SPIN_START else card_depth(s)) - camera_at(s).y
        data.dof.keyframe_insert("focus_distance", frame=frame)
    return camera


def streak_strength(rarity, s):
    """How strongly bright light streaks: alike until the blinks tell the
    rarities apart."""
    strength = lerp(0.12, 0.0 if rarity == 3 else 0.12, smooth(progress(s, BLINKS[0], BLINKS[0] + BLINK_BLEND)))
    return lerp(strength, 0.18 if rarity == 5 else strength, smooth(progress(s, BLINKS[1], BLINKS[1] + BLINK_BLEND)))


def setup_compositor(scene, rarity):
    """What a lens adds to bright light: a little bloom, and streaks."""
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
    star = tree.nodes.new("CompositorNodeGlare")
    star.inputs["Type"].default_value = "Streaks"
    star.inputs["Threshold"].default_value = 9
    star.inputs["Streaks"].default_value = 2
    star.inputs["Fade"].default_value = 0.92
    for frame in ALL_FRAMES:
        key_value(star.inputs["Strength"], frame, streak_strength(rarity, seconds_at(frame)))
    tree.links.new(bloom.outputs["Image"], star.inputs["Image"])
    out = tree.nodes.new("NodeGroupOutput")
    tree.links.new(star.outputs["Image"], out.inputs[0])
    scene.compositing_node_group = tree


# --- track export ---------------------------------------------------------


def write_track(scene, camera, card, rarity, path):
    """Everything the bot needs to draw over the clip. Per frame: the label
    box and the whole card on screen (corners top-left, top-right,
    bottom-right, bottom-left, in output pixels), how squarely the face points
    at the camera, the sweep position, and the label opacity. Once: when the
    card lands, when the rank letter hits it, and the label box in card UVs
    (left, top, right, bottom; v runs up) for matching the sweep."""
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
        "width": WIDTH, "height": HEIGHT, "fps": FPS, "land": LAND, "rank": RANK_AT[rarity],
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
    card = build_card(scene, rarity, palette, tier, emblem)
    build_lights(scene, rarity)
    animate_card(card, rarity)
    animate_sweeps(card.data.materials[0])
    build_pack(scene, rarity, foil, pack_print)
    build_scraps(scene, seed)
    build_confetti(scene, palette, "Confetti", tier["burst"], LAND, seed + 1)
    if tier["encore"]:
        build_confetti(scene, palette, "Encore", tier["encore"], RANK_AT[rarity], seed + 3)
    build_embers(scene, palette, tier, seed)
    camera = animate_camera(scene, rarity)
    setup_compositor(scene, rarity)
    if bpy.context.window is not None:
        bpy.context.window.scene = scene
    return scene, camera, card


def render(scene, camera, card, rarity, out_dir, only_frames=None, percent=100, missing=False):
    os.makedirs(out_dir, exist_ok=True)
    write_track(scene, camera, card, rarity, os.path.join(out_dir, "track.json"))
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
    render(scene, camera, card, args.rarity, args.out, only, args.percent, args.missing)


if __name__ == "__main__" and bpy.app.background:
    main()
