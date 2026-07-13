#!/usr/bin/env python3
"""
Meccha Chameleon — diagnostic dump.

Run this with the GAME OPEN (a match loaded, at least one other player visible
is ideal). It reuses the ESP engine in meccha_chameleon_tools/core.py to dump:

  * process / globals / module base
  * resolved offsets + extra offsets useful for the skeleton feature
  * camera (loc/rot/fov), game window size + aspect
  * per player: world pos, health (validates the "dead dot disappears" fix),
    the SkeletalMeshComponent (Mesh) pointer, and heuristic candidates for
    ComponentToWorld + the bone-transform array (needed to build the skeleton)

It only READS memory. It writes nothing to the game. Output goes to the console
AND to  meccha_diag_output.txt  next to this script — send me that file.

Usage:
    python meccha_diag.py
"""
import os
import sys
import math
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
# Import core.py directly (no package __init__, which would pull in PyQt).
sys.path.insert(0, os.path.join(HERE, "meccha_chameleon_tools"))

try:
    import core  # meccha_chameleon_tools/core.py
except Exception as e:
    print("FATAL: could not import core.py:", e)
    sys.exit(1)

from core import (  # noqa: E402
    MecchaESP, rp, ru32, rfloat, rvec3, rvec3_f, rfquat, dist,
)

OUT_PATH = os.path.join(HERE, "meccha_diag_output.txt")
_lines = []


def emit(*args):
    line = " ".join(str(a) for a in args)
    print(line)
    _lines.append(line)


def hx(v):
    try:
        return f"0x{v:X}"
    except Exception:
        return str(v)


def looks_like_ptr(p):
    return isinstance(p, int) and 0x10000 <= p <= 0x7FFFFFFFFFFF


def quat_mag(q):
    return math.sqrt(sum(c * c for c in q))


# ---- corrected camera basis (matches the fixed ui.rotation_to_axes) ----------
def rotation_to_axes(rot):
    pitch, yaw, roll = [math.radians(x) for x in rot]
    sp, cp = math.sin(pitch), math.cos(pitch)
    sy, cy = math.sin(yaw), math.cos(yaw)
    sr, cr = math.sin(roll), math.cos(roll)
    forward = (cp * cy, cp * sy, sp)
    right = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    up = (-(cr * sp * cy + sr * sy), sr * cy - cr * sp * sy, cr * cp)
    return forward, right, up


def w2s(world, cam, sw, sh):
    fwd, rgt, up = rotation_to_axes(cam["rot"])
    d = (world[0] - cam["loc"][0], world[1] - cam["loc"][1], world[2] - cam["loc"][2])
    vx = d[0] * fwd[0] + d[1] * fwd[1] + d[2] * fwd[2]
    vy = d[0] * rgt[0] + d[1] * rgt[1] + d[2] * rgt[2]
    vz = d[0] * up[0] + d[1] * up[1] + d[2] * up[2]
    if vx <= 0.1:
        return None
    aspect = sw / sh
    t = math.tan(math.radians(cam["fov"]) / 2.0)
    ndc_x = vy / (vx * t)
    ndc_y = vz / (vx * t / aspect)
    return ((1.0 + ndc_x) * sw / 2.0, (1.0 - ndc_y) * sh / 2.0)


def game_window_size():
    try:
        import win32gui
        hwnd = win32gui.FindWindow(None, "Chameleon  ")
        if not hwnd:
            return None, 0
        r = win32gui.GetClientRect(hwnd)
        return (r[2] - r[0], r[3] - r[1]), hwnd
    except Exception as e:
        emit("  (window lookup failed:", e, ")")
        return None, 0


# ---- heuristic scans on a SkeletalMeshComponent ------------------------------
def scan_component_to_world(pm, comp, ref_pos, span=0x600):
    """FTransform (LWC double): quat(4d)+translation(3d)+scale(3d). Find the one
    whose translation sits on top of the pawn root position."""
    hits = []
    for off in range(0, span, 8):
        try:
            q = rfquat(pm, comp + off)              # 4 doubles
        except Exception:
            continue
        m = quat_mag(q)
        if not (0.85 <= m <= 1.15):
            continue
        trans = rvec3(pm, comp + off + 32)          # 3 doubles after quat
        if any(abs(c) > 1e7 or c != c for c in trans):
            continue
        if ref_pos and dist(trans, ref_pos) <= 400.0:
            hits.append((off, m, trans))
    return hits


def scan_pawn_for_mesh(esp, pawn, span=0x600):
    """Reflection can name a 'Mesh' property whose offset points at a shared
    template on these BP classes. Instead, walk the pawn for heap pointers whose
    object class name mentions Skeletal/Mesh — that is the real component."""
    pm = esp.pm
    hits = []
    for off in range(0x100, span, 8):
        ptr = rp(pm, pawn + off)
        if not looks_like_ptr(ptr) or ptr >= 0x7FF000000000:  # skip module range
            continue
        try:
            cn = esp.objects.class_name(ptr)
        except Exception:
            cn = None
        if cn and ("Skeletal" in cn or "MeshComponent" in cn):
            hits.append((off, ptr, cn))
    return hits


def scan_bone_array(pm, comp, span=0xA00):
    """TArray<FTransform>: ptr @ off, int32 count @ off+8, int32 max @ off+0xC.
    Root bone's transform should have a near-unit quaternion."""
    hits = []
    for off in range(0, span, 8):
        ptr = rp(pm, comp + off)
        if not looks_like_ptr(ptr):
            continue
        count = ru32(pm, comp + off + 8)
        cap = ru32(pm, comp + off + 0xC)
        if not (2 <= count <= 300 and count <= cap <= count + 400):
            continue
        q0 = rfquat(pm, ptr)                         # first element quat
        m = quat_mag(q0)
        if 0.85 <= m <= 1.15:
            hits.append((off, count, cap, ptr, m))
    return hits


def main():
    emit("=" * 70)
    emit("MECCHA CHAMELEON DIAGNOSTIC")
    emit("=" * 70)

    try:
        esp = MecchaESP()
    except Exception as e:
        emit("FATAL: could not attach to game / find globals:", e)
        emit("Make sure the game is running and you are in a match.")
        _flush()
        return

    pm = esp.pm
    emit("process id       :", esp.pm.process_id)
    emit("globals_ok       :", esp.globals_ok())
    emit("GUObjectArray    :", hx(esp.guobject_array))
    emit("FNamePool        :", hx(esp.fname_pool))

    emit("\n--- resolved offsets (existing) ---")
    for k, v in sorted(esp.offsets.items()):
        emit(f"  {k:45s} {hx(v)}")

    emit("\n--- extra offset probes (for skeleton) ---")
    probes = [
        ("Character", "Mesh"), ("ACharacter", "Mesh"), ("Pawn", "Mesh"),
        ("Character", "CapsuleComponent"),
        ("SkeletalMeshComponent", "SkeletalMesh"),
        ("SkinnedMeshComponent", "SkeletalMesh"),
        ("SceneComponent", "ComponentToWorld"),
        ("SceneComponent", "RelativeRotation"),
        ("SceneComponent", "RelativeScale3D"),
    ]
    for cls, prop in probes:
        try:
            off = esp.resolver.resolve(cls, prop)
        except Exception:
            off = None
        emit(f"  {cls}::{prop:20s} -> {hx(off) if off is not None else 'NOT FOUND'}")

    mesh_off = None
    for cls in ("Character", "ACharacter", "Pawn"):
        try:
            mesh_off = esp.resolver.resolve(cls, "Mesh")
        except Exception:
            mesh_off = None
        if mesh_off is not None:
            emit(f"  => using Mesh offset from {cls}::Mesh = {hx(mesh_off)}")
            break

    emit("\n--- camera / projection ---")
    cam = esp.get_camera()
    if not cam:
        emit("  camera NOT available (are you in a match?)")
    else:
        emit("  loc :", tuple(round(c, 2) for c in cam["loc"]))
        emit("  rot :", tuple(round(c, 3) for c in cam["rot"]))
        emit("  fov :", round(cam["fov"], 3))
    size, hwnd = game_window_size()
    emit("  game window hwnd :", hx(hwnd))
    if size:
        emit("  client size      :", size, " aspect:", round(size[0] / size[1], 4))
    else:
        emit("  client size      : UNKNOWN (defaulting 1920x1080)")
        size = (1920, 1080)

    emit("\n--- players ---")
    try:
        players = list(esp.iter_players(include_local=True))
    except Exception as e:
        players = []
        emit("  iter_players failed:", e)
    emit("  count:", len(players))

    local_spectating = False
    dumped_mesh = 0
    for i, pd in enumerate(players):
        pawn = pd["actor"]
        ps = pd["player_state"]
        is_local = pd["is_local"]
        try:
            cname = esp.objects.class_name(pawn)
        except Exception:
            cname = "?"
        root = esp.get_actor_root_pos(pawn)
        hp = None
        try:
            hp = esp.get_health(pawn, ps)
        except Exception as e:
            hp = ("err", str(e))
        emit(f"\n  [{i}] {'LOCAL ' if is_local else ''}pawn={hx(pawn)} class={cname}")
        emit(f"      role={pd.get('role')} root_pos={tuple(round(c,1) for c in root) if root else None}")
        emit(f"      health={hp}")
        if cam and root:
            s = w2s(root, cam, size[0], size[1])
            emit(f"      projected screen (corrected basis) = "
                 f"{tuple(round(v) for v in s) if s else 'behind camera'}")

        is_spectate = "Spectate" in cname
        if is_local and is_spectate:
            local_spectating = True

        # Only scan LIVING characters for the skeleton; spectate pawns have no
        # useful mesh. Cap the dump so the file stays readable.
        if is_spectate or dumped_mesh >= 3:
            continue

        # Find the REAL skeletal mesh component by walking the pawn for a heap
        # pointer to a *MeshComponent object (reflection's 'Mesh' offset pointed at
        # a shared template on these BP classes, so trust the object class name).
        mesh_hits = scan_pawn_for_mesh(esp, pawn)
        emit(f"      Mesh-component pointers found on pawn (offset -> ptr class):")
        if not mesh_hits:
            emit(f"        (none — reflection said Mesh @ +{hx(mesh_off)})")
            continue
        for off, ptr, cn in mesh_hits:
            emit(f"        +{hx(off)} -> {hx(ptr)}  {cn}")
        dumped_mesh += 1

        # Use the first skeletal component for the deep scan.
        mesh = next((ptr for _, ptr, cn in mesh_hits if "Skeletal" in cn), mesh_hits[0][1])
        emit(f"      scanning skeletal component {hx(mesh)}:")

        c2w = scan_component_to_world(pm, mesh, root)
        emit(f"        ComponentToWorld candidates (offset, |quat|, translation):")
        if not c2w:
            emit("          (none found within 400u of root)")
        for off, m, tr in c2w[:6]:
            emit(f"          +{hx(off)}  |q|={round(m,3)}  T={tuple(round(c,1) for c in tr)}")

        bones = scan_bone_array(pm, mesh)
        emit(f"        bone-array candidates (offset, count, max, dataptr, |quat0|):")
        if not bones:
            emit("          (none found)")
        for off, count, cap, ptr, m in bones[:8]:
            emit(f"          +{hx(off)}  count={count} max={cap} ptr={hx(ptr)} |q0|={round(m,3)}")

    if local_spectating:
        emit("\n  *** WARNING: your LOCAL pawn is a SpectatePawn — you were dead/")
        emit("      spectating. Skeleton offsets need a run while you are ALIVE and")
        emit("      on foot. Re-run this during a live round. ***")

    emit("\n" + "=" * 70)
    emit("DONE. Send me the file:", OUT_PATH)
    emit("Best data: run while in a live match with 1-2 other players on screen.")
    emit("=" * 70)
    _flush()


def _flush():
    try:
        with open(OUT_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(_lines))
    except Exception as e:
        print("could not write output file:", e)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        emit("UNHANDLED ERROR:", repr(e))
        import traceback
        emit(traceback.format_exc())
        _flush()
