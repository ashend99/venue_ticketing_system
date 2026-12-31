"""Builds the curved-screen hall: room-models/cinema-curved/model.glb and seats.json.

A 200-seat hall with a 16 x 6.69 m (2.39:1) curved screen. Rows A to K have seats 1-5, an aisle,
then 6-17; row L has 1-5 and 6-13. Change the sizes below and run again from the project folder:

    blender --background --factory-startup --python room-models/tools/cinema_curved.py

Blender axes: X = right when facing the screen, Y = towards the screen, Z = up.
"""

import json
import math
import random
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

OUT_DIR = Path(__file__).resolve().parent.parent / "cinema-curved"

ROWS, PITCH, RISE = 12, 1.15, 0.35  # row count, row spacing, step height (m)
SEAT_W = 0.86  # centre-to-centre seat spacing
# Seats are numbered from the viewer's right, so seats 1-5 are the right-hand block.
LEFT_SEATS, RIGHT_SEATS = 12, 5
BACK_ROW_LEFT = 8  # row L has seats 6-13 on the left
BACK_ROW_SHIFT = 6  # and they start six places out from the aisle
AISLE_W, SIDE_W = 1.4, 1.75  # middle and side stair widths
HALF_W = (SEAT_W * (LEFT_SEATS + RIGHT_SEATS) + AISLE_W + 2 * SIDE_W) / 2
WALL_X = HALF_W + 0.35
FRONT_Y = (ROWS - 1) * PITCH  # y position of row A
SCREEN_Y, CEIL_Z, BACK_Y = FRONT_Y + 10.0, 10.8, -3.6
SCREEN_W, SCREEN_H, SCREEN_Z = 16.0, 6.69, 2.6  # screen size and height of its lower edge
LEFT_X0 = -HALF_W + SIDE_W  # first seat edge of the left block
AISLE_X0 = LEFT_X0 + LEFT_SEATS * SEAT_W
AISLE_X1 = AISLE_X0 + AISLE_W
STAIRS = [(-HALF_W, LEFT_X0), (AISLE_X0, AISLE_X1), (HALF_W - SIDE_W, HALF_W)]

random.seed(7)  # same wall pattern on every run
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def material(name, rgb, rough=0.6, glow=0.0, metal=0.0, sheen=0.0):
    """Principled material; glow > 0 makes it emit its own colour."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Sheen Weight"].default_value = sheen
    bsdf.inputs["Sheen Tint"].default_value = (1.0, 0.12, 0.12, 1)
    bsdf.inputs["Sheen Roughness"].default_value = 0.35
    if glow:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1)
        bsdf.inputs["Emission Strength"].default_value = glow
    return mat


velvet = material("Red velvet", (0.25, 0.0, 0.002), 0.74, sheen=0.28)
black = material("Black plastic", (0.008, 0.008, 0.012), 0.35)
gold = material("Brushed gold", (0.75, 0.48, 0.16), 0.28, metal=1.0)
leather = material("Black leather", (0.012, 0.009, 0.009), 0.3)
chrome = material("Chrome", (0.75, 0.76, 0.80), 0.12, metal=1.0)
velvet_dark = material("Dark velvet", (0.10, 0.0, 0.004), 0.7, sheen=0.4)
door_mat = material("Door wood", (0.16, 0.055, 0.018), 0.35)
exit_green = material("Exit sign", (0.0, 0.75, 0.18), glow=5)
letter_white = material("Sign lettering", (1.0, 1.0, 1.0), glow=3)
carpet = material("Carpet", (0.010, 0.008, 0.018), 0.95)
wall_mat = material("Wall", (0.006, 0.007, 0.018), 0.8)
panel_mat = material("Acoustic panel", (0.018, 0.022, 0.055), 0.45)
blue_led = material("Blue LED", (0.012, 0.035, 1.0), glow=7)
warm_led = material("Downlight", (1.0, 0.78, 0.52), glow=14)
screen_mat = material("Screen", (0.55, 0.53, 0.66), 0.9)
screen_mat.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (
    0.45,
    0.43,
    0.72,
    1,
)
screen_mat.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 0.42


def mesh_object(name, verts, faces, mat):
    """Create an object from raw vertices and faces."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def box(name, x0, x1, y0, y1, z0, z1, mat, bevel=0.0):
    """Axis-aligned box between two corners, optionally with rounded edges."""
    verts = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    obj = mesh_object(name, verts, faces, mat)
    if bevel:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments = bevel, 4
        for poly in obj.data.polygons:
            poly.use_smooth = True
    return obj


def cylinder(radius, depth, location, mat):
    """Small upright cylinder."""
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=radius, depth=depth, location=location)
    bpy.context.object.data.materials.append(mat)
    return bpy.context.object


TILT = math.radians(7)  # backrest recline
PIVOT = Vector((0, -0.30, 0.45))
RECLINE = Matrix.Translation(PIVOT) @ Matrix.Rotation(TILT, 4, "X") @ Matrix.Translation(-PIVOT)
ARM_W = 0.18  # width of the shared armrest


def join(parts, name):
    """Bake bevels and merge parts into one mesh object."""
    bpy.ops.object.select_all(action="DESELECT")
    for part in parts:
        part.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    obj = bpy.context.object
    obj.data.transform(obj.matrix_world)
    obj.matrix_world.identity()
    obj.name = name
    return obj


def build_chair():
    """Recliner body facing +Y, without arms (neighbouring seats share them)."""
    half = (SEAT_W - ARM_W) / 2 + 0.008
    fixed = [
        box("base", -half, half, -0.36, 0.36, 0.05, 0.34, velvet_dark, 0.03),
        box("footrest", -half, half, 0.33, 0.47, 0.07, 0.40, velvet, 0.055),
        box("seat", -half, half, -0.22, 0.49, 0.37, 0.55, velvet, 0.085),
        box("foot seam", -half + 0.05, half - 0.05, 0.466, 0.472, 0.155, 0.163, velvet_dark),
    ]
    for side in (-1, 1):
        fixed.append(
            box("foot", side * 0.27 - 0.03, side * 0.27 + 0.03, 0.22, 0.30, 0.0, 0.06, black)
        )
    back = [
        box("shell", -half, half, -0.44, -0.27, 0.20, 1.04, velvet_dark, 0.045),
        box("back cushion", -half + 0.035, half - 0.035, -0.33, -0.13, 0.55, 1.00, velvet, 0.09),
        box("headrest", -half + 0.01, half - 0.01, -0.47, -0.17, 0.98, 1.31, velvet, 0.13),
        box("number plate", -0.065, 0.065, -0.450, -0.435, 0.83, 0.93, chrome, 0.006),
    ]
    for side in (-1, 1):  # the two stitched seams on the headrest
        x = side * 0.20
        back.append(box("seam", x - 0.004, x + 0.004, -0.174, -0.166, 1.06, 1.23, velvet_dark))
    bpy.context.view_layer.update()
    for part in back:
        part.data.transform(RECLINE)
    return join(fixed + back, "Chair body")


def build_arm():
    """Wide armrest with a rounded front and a chrome cup holder."""
    profile = [
        (-0.38, 0.03),
        (0.49, 0.03),
        (0.49, 0.52),
        (0.465, 0.605),
        (0.40, 0.655),
        (0.30, 0.672),
        (-0.38, 0.672),
    ]  # side view as (y, z)
    n, half = len(profile), ARM_W / 2
    verts = [(x, y, z) for x in (-half, half) for y, z in profile]
    faces = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    faces += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    body = mesh_object("arm body", verts, faces, velvet)
    mod = body.modifiers.new("Bevel", "BEVEL")
    mod.width, mod.segments = 0.045, 5
    for poly in body.data.polygons:
        poly.use_smooth = True
    parts = [
        body,
        box("front panel", -half + 0.025, half - 0.025, 0.485, 0.497, 0.08, 0.50, velvet, 0.005),
        cylinder(0.062, 0.022, (0, 0.27, 0.677), chrome),
        cylinder(0.046, 0.006, (0, 0.27, 0.690), black),
    ]
    return join(parts, "Chair arm")


# ---- Seating, tiers and three lit stairs ---------------------------------
template, arm_template = build_chair(), build_arm()
xs_left = [LEFT_X0 + SEAT_W * (i + 0.5) for i in range(LEFT_SEATS)]
xs_right = [AISLE_X1 + SEAT_W * (i + 0.5) for i in range(RIGHT_SEATS)]


def number_label(number):
    """Flat text for a seat number, shared by every seat with that number."""
    curve = bpy.data.curves.new(f"Number {number}", "FONT")
    curve.body, curve.size = str(number), 0.075
    curve.align_x, curve.align_y = "CENTER", "CENTER"
    curve.materials.append(black)
    return curve


labels = {n: number_label(n) for n in range(1, LEFT_SEATS + RIGHT_SEATS + 1)}


seat_places = []


def step_light(x0, x1, y, z):
    """Blue strip marking the edge of a step."""
    box("Step light", x0 + 0.06, x1 - 0.06, y - 0.025, y + 0.025, z, z + 0.015, blue_led)


for r in range(ROWS):  # r = 0 is row A, nearest the screen
    letter = chr(ord("A") + r)
    y, z = (ROWS - 1 - r) * PITCH, r * RISE
    edge = y + PITCH / 2
    box(f"Tier {letter}", -WALL_X, WALL_X, y - PITCH / 2, edge, -0.1, z, carpet)
    # Seats are numbered from the right: 1-10 in the right block, 11-18 in the left
    if r == ROWS - 1:  # the back row's left block is further out, partly over the side stairs
        nearest = AISLE_X0 - SEAT_W * (BACK_ROW_SHIFT + 0.5)
        left = [nearest - SEAT_W * i for i in reversed(range(BACK_ROW_LEFT))]
    else:
        left = xs_left
    for number, x in enumerate(reversed(left + xs_right), start=1):
        seat = bpy.data.objects.new(f"Seat {letter}{number}", template.data)
        seat.location = (x, y, z)
        seat_places.append((letter, number, x, y, z))
        scene.collection.objects.link(seat)
        tag = bpy.data.objects.new(f"Label {letter}{number}", labels[number])
        tag.location = Vector((x, y, z)) + RECLINE @ Vector((0, -0.452, 0.88))
        tag.rotation_euler.x = math.radians(90) + TILT
        scene.collection.objects.link(tag)
    for start, count in ((left[0] - SEAT_W / 2, len(left)), (AISLE_X1, RIGHT_SEATS)):
        for i in range(count + 1):  # one arm between seats, plus both ends
            arm = bpy.data.objects.new(f"Arm {letter}", arm_template.data)
            arm.location = (start + i * SEAT_W, y, z)
            scene.collection.objects.link(arm)
    for x0, x1 in STAIRS:
        step_light(x0, x1, edge - 0.04, z)
        if r:  # half step so each row drop reads as two comfortable stairs
            box("Half step", x0, x1, edge, edge + 0.5, z - RISE, z - RISE / 2, carpet)
            step_light(x0, x1, edge + 0.46, z - RISE / 2)
bpy.data.objects.remove(template)
bpy.data.objects.remove(arm_template)

box("Rear landing", -WALL_X, WALL_X, BACK_Y, -PITCH / 2, -0.1, (ROWS - 1) * RISE, carpet)
box("Front floor", -WALL_X, WALL_X, FRONT_Y + PITCH / 2, SCREEN_Y, -0.2, 0.0, carpet)

# ---- Shell, screen and ceiling -------------------------------------------
box("Screen wall", -WALL_X - 0.3, WALL_X + 0.3, SCREEN_Y, SCREEN_Y + 0.3, -0.2, CEIL_Z, wall_mat)
SCREEN_HALF, RADIUS = SCREEN_W / 2, 19.0  # half width and curve radius of the screen
SCREEN_TOP = SCREEN_Z + SCREEN_H


def curve_y(x, offset):
    """Depth of the curved screen: the edges bend towards the audience."""
    return SCREEN_Y - offset - (RADIUS - math.sqrt(RADIUS**2 - x**2))


def curved_band(name, half, z0, z1, offset, mat, steps=64):
    """A vertical band following the screen curve."""
    verts, faces = [], []
    for i in range(steps + 1):
        x = -half + 2 * half * i / steps
        verts += [(x, curve_y(x, offset), z0), (x, curve_y(x, offset), z1)]
    for i in range(steps):
        a = i * 2
        faces.append((a, a + 2, a + 3, a + 1))
    return mesh_object(name, verts, faces, mat)


curved_band("Screen surround", WALL_X - 0.02, SCREEN_Z - 0.4, SCREEN_TOP + 0.4, 0.30, black)
curved_band("Screen", SCREEN_HALF, SCREEN_Z, SCREEN_TOP, 0.36, screen_mat)
for z in (SCREEN_Z - 0.15, SCREEN_TOP + 0.10):  # gold frame lines make the curve easy to see
    curved_band("Screen frame", SCREEN_HALF + 0.1, z, z + 0.07, 0.40, gold)
curved_band("Stage light", SCREEN_HALF + 0.3, SCREEN_Z - 0.52, SCREEN_Z - 0.46, 0.42, blue_led)

for side in (-1, 1):
    x0, x1 = sorted((side * WALL_X, side * (WALL_X + 0.3)))
    box("Side wall", x0, x1, BACK_Y, SCREEN_Y, -0.2, CEIL_Z, wall_mat)
box("Ceiling", -WALL_X - 0.3, WALL_X + 0.3, BACK_Y, SCREEN_Y + 0.3, CEIL_Z, CEIL_Z + 0.2, wall_mat)

for x in (-6.0, -2.0, 2.0, 6.0):
    for i in range(7):
        cylinder(0.055, 0.02, (x, 1.0 + i * 2.6, CEIL_Z - 0.01), warm_led)
for x in (-4.0, 4.0):
    box("Ceiling trough", x - 0.16, x + 0.16, 0.0, SCREEN_Y - 3.0, CEIL_Z - 0.10, CEIL_Z, black)
    box(
        "Ceiling LED",
        x - 0.02,
        x + 0.02,
        0.0,
        SCREEN_Y - 3.0,
        CEIL_Z - 0.115,
        CEIL_Z - 0.10,
        blue_led,
    )


# ---- Faceted acoustic walls with blue light lines --------------------------
def led_line(start, end):
    """Thin glowing bar between two points."""
    start, end = Vector(start), Vector(end)
    curve = bpy.data.curves.new("LED line", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution = "3D", 0.028, 1
    spline = curve.splines.new("POLY")
    spline.points.add(1)
    spline.points[0].co, spline.points[1].co = (*start, 1), (*end, 1)
    curve.materials.append(blue_led)
    scene.collection.objects.link(bpy.data.objects.new("LED line", curve))


glow_mat = material("Panel glow", (0.018, 0.022, 0.055), 0.45)
_nodes, _links = glow_mat.node_tree.nodes, glow_mat.node_tree.links
_attr, _power = _nodes.new("ShaderNodeAttribute"), _nodes.new("ShaderNodeMath")
_scale, _bsdf = _nodes.new("ShaderNodeMath"), _nodes["Principled BSDF"]
_attr.attribute_name = "glow"
_power.operation, _power.inputs[1].default_value = "POWER", 3.0
_scale.operation, _scale.inputs[1].default_value = "MULTIPLY", 1.6
_links.new(_attr.outputs["Fac"], _power.inputs[0])
_links.new(_power.outputs[0], _scale.inputs[0])
_links.new(_scale.outputs[0], _bsdf.inputs["Emission Strength"])
_bsdf.inputs["Emission Color"].default_value = (0.01, 0.03, 1.0, 1)


def glow_facet(a, b, apex, lift):
    """Overlay one facet, brightest along edge a-apex and dark at corner b."""
    obj = mesh_object("Glow", [Vector(v) + lift for v in (a, b, apex)], [(0, 1, 2)], glow_mat)
    values = obj.data.attributes.new("glow", "FLOAT", "POINT")
    values.data.foreach_set("value", [1.0, 0.0, 1.0])


CELL = 1.6
DOOR_Y0, DOOR_Y1 = FRONT_Y + 1.5, FRONT_Y + 3.7
for side in (-1, 1):
    face_x = side * (WALL_X - 0.02)
    for col in range(int((SCREEN_Y - 1.0) / CELL)):
        y0 = 0.4 + col * CELL
        y1 = y0 + CELL
        floor = max(0.0, (ROWS - 1 - y0 / PITCH) * RISE)
        near_door = y1 > DOOR_Y0 - 0.3 and y0 < DOOR_Y1 + 0.3  # panels follow the slope
        for row in range(6):
            z0 = 0.9 + row * CELL
            z1 = z0 + CELL
            if z0 < floor + 0.7 or z1 > CEIL_Z - 0.1 or (near_door and z0 < 3.6):
                continue
            corners = [(face_x, y0, z0), (face_x, y1, z0), (face_x, y1, z1), (face_x, y0, z1)]
            apex = (face_x - side * random.uniform(0.12, 0.34), (y0 + y1) / 2, (z0 + z1) / 2)  # noqa: S311
            mesh_object(
                "Panel", [*corners, apex], [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)], panel_mat
            )
            if random.random() < 0.55:  # light two edges meeting at the apex  # noqa: S311
                first, second = random.sample(range(4), 2)
                inset = Vector((-side * 0.02, 0, 0))
                led_line(Vector(corners[first]) + inset, Vector(apex) + inset)
                led_line(Vector(corners[second]) + inset, Vector(apex) + inset)
                for i in (first, second):
                    glow_facet(corners[i], corners[(i + 1) % 4], apex, inset / 2)
    for y in (2.0, 7.0, 12.0):
        x0, x1 = sorted((side * (WALL_X - 0.65), side * (WALL_X - 0.30)))
        z = (ROWS - 1 - y / PITCH) * RISE + 2.6
        box("Speaker", x0, x1, y, y + 0.6, z, z + 0.55, black, 0.03)


# ---- Exit doors at floor level, left and right ----------------------------
def exit_door(side):
    """Double wooden door with gold frame, push bars and a lit EXIT sign."""

    def slab(name, depth0, depth1, y0, y1, z0, z1, mat, bevel=0.0):
        """Box measured as depth out from the side wall."""
        x0, x1 = sorted((side * (WALL_X - depth0), side * (WALL_X - depth1)))
        return box(name, x0, x1, y0, y1, z0, z1, mat, bevel)

    mid = (DOOR_Y0 + DOOR_Y1) / 2
    slab("Door frame", 0, 0.08, DOOR_Y0 - 0.15, DOOR_Y1 + 0.15, 0, 2.85, gold, 0.02)
    for y0, y1 in ((DOOR_Y0, mid - 0.02), (mid + 0.02, DOOR_Y1)):
        slab("Door leaf", 0.06, 0.13, y0, y1, 0.02, 2.70, door_mat, 0.015)
    for y in (mid - 0.45, mid + 0.12):
        slab("Push bar", 0.15, 0.20, y, y + 0.33, 1.05, 1.13, gold, 0.02)
    slab("Sign box", 0.0, 0.14, mid - 0.55, mid + 0.55, 3.0, 3.45, exit_green, 0.03)
    curve = bpy.data.curves.new("EXIT", "FONT")
    curve.body, curve.size = "EXIT", 0.34
    curve.align_x, curve.align_y = "CENTER", "CENTER"
    curve.materials.append(letter_white)
    text = bpy.data.objects.new("Exit lettering", curve)
    text.location = (side * (WALL_X - 0.15), mid, 3.22)
    text.rotation_euler = (math.radians(90), 0, math.radians(-90 * side))
    scene.collection.objects.link(text)


exit_door(-1)
exit_door(1)


# ---- Writing the files ---------------------------------------------------
def to_srgb(value: float) -> float:
    """Encode a linear colour channel for storage in an 8-bit image."""
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def bake_panel_glow() -> None:
    """Swap the node-based wall glow (which GLB cannot store) for a gradient texture."""
    width, height = 128, 4
    image = bpy.data.images.new("panel_glow", width, height)
    row = []
    for i in range(width):
        strength = (i / (width - 1)) ** 3  # same falloff as the Blender material
        row += [to_srgb(c * strength) for c in (0.01, 0.03, 1.0)] + [1.0]
    image.pixels = row * height
    image.pack()

    material = bpy.data.materials["Panel glow"]
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = nodes["Principled BSDF"]
    for link in list(links):
        if link.to_node == bsdf:
            links.remove(link)
    texture = nodes.new("ShaderNodeTexImage")
    texture.image, texture.extension = image, "EXTEND"
    links.new(texture.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1.6

    # Each vertex's glow amount becomes its horizontal position on the gradient
    for obj in bpy.data.objects:
        if obj.type != "MESH" or "glow" not in obj.data.attributes:
            continue
        mesh = obj.data
        values = [item.value for item in mesh.attributes["glow"].data]
        uv = mesh.uv_layers.new(name="UVMap")
        for loop in mesh.loops:
            u = 0.005 + 0.99 * values[loop.vertex_index]
            uv.data[loop.index].uv = (u, 0.5)


def write_seats() -> None:
    """Write seats.json from the places the chairs were put, in the viewer's axes (y up)."""
    seats = [
        {
            "seat_key": f"{row}{number}",
            "section": "odc",
            "row": row,
            "number": str(number),
            "x": round(x, 2),
            "y": round(z + 0.65, 2),
            "z": round(-y - 0.1, 2),
        }
        for row, number, x, y, z in seat_places
    ]
    screen = SCREEN_Y - 0.36
    data = {
        "sections": [{"key": "odc", "name": "ODC"}],
        "view": {
            "focus": [0, round(SCREEN_Z + SCREEN_H / 2, 2), -round(screen, 2)],
            "eyeHeight": 0.75,
            "overview": {
                "target": [0, 4.8, -13],
                "alpha": 1.5708,
                "beta": 1.23,
                "radius": 17,
                "minRadius": 6,
                "maxRadius": 17,
                "minBeta": 0.7,
                "maxBeta": 1.3,
                "bounds": {
                    "min": [-(WALL_X - 1), 1, -(screen - 2.5)],
                    "max": [WALL_X - 1, CEIL_Z - 0.5, -BACK_Y - 0.5],
                },
            },
        },
        "seats": seats,
    }
    (OUT_DIR / "seats.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"RESULT seats={len(seats)}")  # noqa: T201


OUT_DIR.mkdir(exist_ok=True)
bake_panel_glow()
bpy.ops.export_scene.gltf(
    filepath=str(OUT_DIR / "model.glb"),
    export_format="GLB",
    export_apply=True,
    export_cameras=False,
    export_lights=False,
    use_renderable=True,
)
write_seats()
