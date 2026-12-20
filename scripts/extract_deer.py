#!/usr/bin/env python3
"""
DeerAssetsFactory - Cloud Asset Extractor & Godot 4 Packager
Extracts Terrains, Ground/Grass, Trees, Rocks, Distant Mountains, Skyboxes (Equirectangular),
Weather VFX/Audio, On-Screen Control Buttons, Scope/Binoculars (3D + 2048px Reticles + C# Blueprint),
and bonus Weapons/Animals/Buildings/Vehicles from Unity 6.3 split APKs/bundles.
"""

import argparse
import gc
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw
import trimesh
import UnityPy
from UnityPy.export import Texture2DConverter


def safe_name(s: str) -> str:
    s = re.sub(r'[^\w\-. ]+', '_', str(s or 'unnamed')).strip()
    return s or 'unnamed'


def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)


def save_png(img: Image.Image, path: str):
    ensure_dir(os.path.dirname(path))
    img.save(path, format='PNG')


# ---------------------------------------------------------------------------
# 1. Input Unpacking & Split Merging
# ---------------------------------------------------------------------------
def unpack_inputs(input_dir: str, work_dir: str):
    data_dir = os.path.join(work_dir, 'Data')
    bundles_dir = os.path.join(work_dir, 'bundles')
    ensure_dir(data_dir)
    ensure_dir(bundles_dir)

    il2cpp_path = os.path.join(work_dir, 'libil2cpp.so')

    def extract_zip(zpath: str):
        print(f'[unpack] Reading {zpath} ...', flush=True)
        with zipfile.ZipFile(zpath, 'r') as z:
            for info in z.infolist():
                fn = info.filename
                if info.is_dir():
                    continue
                base = os.path.basename(fn)
                if fn == 'deer/base.apk' or fn == 'base.apk' or fn.endswith('/base.apk'):
                    tmp_apk = os.path.join(work_dir, 'base.apk')
                    with z.open(info) as s, open(tmp_apk, 'wb') as d:
                        shutil.copyfileobj(s, d, 4 * 1024 * 1024)
                    extract_apk_data(tmp_apk, data_dir, bundles_dir)
                    os.remove(tmp_apk)
                elif 'split_UnityDataAssetPack.apk' in fn:
                    tmp_apk = os.path.join(work_dir, 'pack.apk')
                    with z.open(info) as s, open(tmp_apk, 'wb') as d:
                        shutil.copyfileobj(s, d, 4 * 1024 * 1024)
                    extract_apk_data(tmp_apk, data_dir, bundles_dir)
                    os.remove(tmp_apk)
                elif base == 'libil2cpp.so':
                    with z.open(info) as s, open(il2cpp_path, 'wb') as d:
                        shutil.copyfileobj(s, d, 4 * 1024 * 1024)
                elif fn.startswith('Data/'):
                    rel = fn[len('Data/'):]
                    dst = os.path.join(data_dir, rel)
                    ensure_dir(os.path.dirname(dst))
                    with z.open(info) as s, open(dst, 'wb') as d:
                        shutil.copyfileobj(s, d, 2 * 1024 * 1024)
                elif fn.startswith('bundles/') and fn.endswith('.bundle'):
                    dst = os.path.join(bundles_dir, base)
                    with z.open(info) as s, open(dst, 'wb') as d:
                        shutil.copyfileobj(s, d, 2 * 1024 * 1024)
                elif fn.endswith('.bundle'):
                    dst = os.path.join(bundles_dir, base)
                    with z.open(info) as s, open(dst, 'wb') as d:
                        shutil.copyfileobj(s, d, 2 * 1024 * 1024)

    for fn in sorted(os.listdir(input_dir)):
        fp = os.path.join(input_dir, fn)
        if fn.endswith('.zip'):
            extract_zip(fp)
        elif fn.endswith('.apk'):
            extract_apk_data(fp, data_dir, bundles_dir)
        elif fn.endswith('.bundle'):
            shutil.copy2(fp, os.path.join(bundles_dir, fn))

    merge_split_files(data_dir)
    return data_dir, bundles_dir, (il2cpp_path if os.path.exists(il2cpp_path) else None)


def extract_apk_data(apk_path: str, data_dir: str, bundles_dir: str):
    with zipfile.ZipFile(apk_path, 'r') as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            fn = info.filename
            if fn.startswith('assets/bin/Data/'):
                rel = fn[len('assets/bin/Data/'):]
                dst = os.path.join(data_dir, rel)
                ensure_dir(os.path.dirname(dst))
                with z.open(info) as s, open(dst, 'wb') as d:
                    shutil.copyfileobj(s, d, 2 * 1024 * 1024)
            elif fn.startswith('assets/aa/Android/') and fn.endswith('.bundle'):
                dst = os.path.join(bundles_dir, os.path.basename(fn))
                with z.open(info) as s, open(dst, 'wb') as d:
                    shutil.copyfileobj(s, d, 2 * 1024 * 1024)


def merge_split_files(data_dir: str):
    groups = defaultdict(list)
    for root, _, files in os.walk(data_dir):
        for fn in files:
            m = re.match(r'^(.+)\.split(\d+)$', fn)
            if m:
                groups[(root, m.group(1))].append((int(m.group(2)), os.path.join(root, fn)))
    for (root, base), parts in groups.items():
        parts.sort(key=lambda x: x[0])
        out_p = os.path.join(root, base)
        with open(out_p, 'wb') as out_f:
            for _, pp in parts:
                with open(pp, 'rb') as pf:
                    shutil.copyfileobj(pf, out_f, 2 * 1024 * 1024)
                os.remove(pp)
    print(f'[merge] Merged {len(groups)} split asset files in {data_dir}', flush=True)


# ---------------------------------------------------------------------------
# 2. Il2CppDumper & Godot Guide Generation
# ---------------------------------------------------------------------------
def run_il2cpp_dumper(il2cpp_path: str, data_dir: str, dumper_dir: str, scope_out_dir: str):
    meta_path = os.path.join(data_dir, 'Managed', 'Metadata', 'global-metadata.dat')
    if not il2cpp_path or not os.path.exists(il2cpp_path) or not os.path.exists(meta_path):
        print('[il2cpp] Skipping Il2CppDumper (missing libil2cpp.so or global-metadata.dat)', flush=True)
        return
    if not dumper_dir or not os.path.exists(dumper_dir):
        return

    out_tmp = os.path.join(os.path.dirname(il2cpp_path), 'il2cpp_dump')
    ensure_dir(out_tmp)
    exe = os.path.join(dumper_dir, 'Il2CppDumper')
    dll = os.path.join(dumper_dir, 'Il2CppDumper.dll')
    if os.path.exists(exe):
        os.chmod(exe, 0o755)
        cmd = [exe, il2cpp_path, meta_path, out_tmp]
    elif os.path.exists(dll):
        cmd = ['dotnet', dll, il2cpp_path, meta_path, out_tmp]
    else:
        return

    print('[il2cpp] Running Il2CppDumper ...', flush=True)
    try:
        subprocess.run(cmd, input=b'\n', timeout=180, check=False)
    except Exception as e:
        print(f'[il2cpp] Failed: {e}', flush=True)
        return

    dump_cs = os.path.join(out_tmp, 'dump.cs')
    if not os.path.exists(dump_cs):
        print('[il2cpp] dump.cs not produced', flush=True)
        return

    keywords = (
        'DynamicScopeSystem', 'WeaponScope', 'ScopeInfo', 'WeaponFlipUpSights',
        'RangefinderAnimalInfoHud', 'HoldBreathButton', 'HawkEyeButton', 'AimController',
        'TerrainGenerator', 'RandomTerrainGenerator', 'BackgroundTerrain', 'MainTerrain',
        'BackgroundMountainsHolder', 'TerrainGrassCaster', 'WeatherParticle', 'WindManager',
        'EnvironmentProperties', 'BiomeInfo', 'BiomeSettings', 'MobileJoystick',
        'CharacterJoystick', 'AxisTouchButton', 'HuntHud', 'HudSafeArea',
    )
    extracted = []
    with open(dump_cs, 'r', encoding='utf-8', errors='replace') as f:
        text = f.read()

    for kw in keywords:
        # Match class/struct block
        pat = re.compile(rf'(// Namespace:[^\n]*\n[^\n]*(?:class|struct|enum)\s+{re.escape(kw)}\b.*?^\}})', re.M | re.S)
        m = pat.search(text)
        if m:
            extracted.append(m.group(1)[:6000])

    ensure_dir(scope_out_dir)
    dump_out = os.path.join(scope_out_dir, 'scope_and_systems_dump.cs.txt')
    with open(dump_out, 'w', encoding='utf-8') as f:
        f.write('\n\n// ' + '=' * 72 + '\n\n'.join(extracted))
    print(f'[il2cpp] Saved {len(extracted)} key system classes -> {dump_out}', flush=True)


def write_godot_guide(scope_out_dir: str):
    guide = """# Godot 4 Setup Guide — Scope, Binoculars, Map, Skybox & Weather

## 1. Map & Terrain (`01_Map_Terrain_And_Ground/`)
- **16-bit Heightmaps**: `terrains/<Name>/heightmap_16bit.png` aur `heightmap.r16` directly **Godot 4 `Terrain3D` / `HTerrain`** plugin mein import karein.
- **Scale Settings**: Har folder ke `terrain_info.json` mein exact Unity `size` (`width, max_height, length` in meters) aur `treeInstances` (har tree ki position + rotation + scale) diye gaye hain.
- **Quick 1-Click Mesh**: Har terrain ka `<Name>_mesh.glb` bhi ready diya hai — seedha Godot Scene mein drag-drop kar sakte ho!
- **Ground Layers & Grass**: `ground_textures/` mein PBR Diffuse + Normal maps (`_N`) hain, aur `grass_and_foliage/` mein transparent grass billboards (`MultiMeshInstance3D` ke liye perfect).

## 2. Trees, Rocks & Distant Mountains (`02_Trees_Rocks_And_Mountains/`)
- Har mountain (`BackgroundMountains*`, `CanyonWall*`), rock (`MountainRock*`), aur tree (`BigPine`, `Spruce`, `Oak`, `Beech`, `Cactus`, `WallTree*`) **textured `.glb` + `.obj`** format mein hai.
- Godot 4 mein `.glb` drop karte hi mesh + material + texture apne aap link ho jayenge.
- Distant Mountains ko playable map ke bahar ring mein rakhein (Fog enable karke) taaki map endless pahadon jaisa dikhe!

## 3. Skyboxes & Weather (`03_Skyboxes_And_Weather/`)
- **Skybox (Aasman)**: `skyboxes_panorama_godot/*_panorama.png` files ko Godot mein:
  `WorldEnvironment` -> `Environment` -> `Sky` -> `PanoramaSkyMaterial` -> `panorama` mein set karein! (6 separate faces bhi `faces/` mein hain.)
- **Weather (Rain / Snow / Fog)**:
  - `GPUParticles3D` mein `DAX_Rain_0.png` (rain streaks) ya `SnowParticle.png` / `GroundFogPuff.png` lagayein.
  - `weather_audio/` se `RainAmbience.wav`, `SnowAmbience.wav`, `ForestAmbince.wav` loop mein chalayein.

## 4. Controls & HUD (`04_Controls_And_HUD_Buttons/`)
- Saare buttons (`Atlas_JoystickHandle`, `JoystickBG`, `Atlas_Aim`, `Atlas_Binoculars`, `Atlas_Crouch`, `Atlas_Run`, `Atlas_Jump`, `Atlas_Reload`, `Atlas_Bullet`) alag-alag transparent PNGs hain — `TouchScreenButton` / `TextureButton` mein seedha lagayein.

## 5. Scope & Binoculars (Doorbeen) System (`05_Scope_And_Binoculars_System/`)
Original game (`DynamicScopeSystem` + `HoldBreathButton` + `RangefinderAnimalInfoHud`) ka exact working formula:

### A. Binoculars (Doorbeen) Mode:
1. User `Atlas_Binoculars` button dabata hai -> Weapon hide karein aur Binoculars HUD overlay (`Vignette` + `RangeFinderScope` + `CompassSpinningWheel`) dikhayein.
2. **Smooth Multi-Step Zoom**: Camera `fov` ko lerp karein (`70.0 -> 22.0 -> 10.0` degrees = 3x / 7x zoom).
3. **Live Rangefinder Raycast**: Screen center se forward `PhysicsRayQueryParameters3D` ray bhejkar `distance = hit_pos.distance_to(cam_pos)` meters UI label par update karein!
4. **HawkEye / Spot**: Target ray agar Animal ko hit kare toh uska silhouette outline/marker highlight karein.

### B. Rifle Scope + Hold Breath (Sniper System):
1. **Option 1 (Fast Mobile FPS / Dual-FOV)**:
   - Aim (`Atlas_Aim`) dabate hi camera FOV smooth lerp (`70 -> 70 / zoom_factor`, jaise 4x = `17.5`, 8x = `9.0`), reticle PNG (`MarksmanFull2048.png` / `MilDotIlluminatedCenter2048.png`) + `Vignette.png` overlay dikhayein, aur `AimStartSound0.wav` play karein.
2. **Option 2 (Realistic 3D Scope Lens PiP)**:
   - `3d_scopes_and_mods/8xScope.glb` ke lens par ek `SubViewport` camera ka texture render karein taaki sirf scope ke andar zoom dikhe aur aas-paas normal peripheral view rahe!
3. **Hold Breath & Sway (Saans Rokna)**:
   - Normal scope aim mein camera par gentle sine/Perlin sway lagayein (`sin(t * 1.4) * sway_amp`).
   - Hold Breath dabane par `InhaleSound.wav` play karein, `sway_amp` ko `0.05` tak kam karein (max 4–6 sec stamina), aur chhodne/stamina khatam hone par `ExhaleSound.wav` + brief heavy sway!

```gdscript
# Quick Godot 4 Scope + Hold Breath + Rangefinder snippet
extends Camera3D

@export var normal_fov := 70.0
@export var scope_zoom := 4.0 # 2x, 4x, 8x
var is_scoping := false
var holding_breath := false
var sway_time := 0.0

func _process(delta: float) -> void:
    var target_fov := (normal_fov / scope_zoom) if is_scoping else normal_fov
    fov = lerp(fov, target_fov, delta * 12.0)

    if is_scoping:
        sway_time += delta * (0.6 if holding_breath else 1.8)
        var amp := (0.0005 if holding_breath else 0.004)
        rotation.x += sin(sway_time * 1.7) * amp
        rotation.y += cos(sway_time * 1.1) * amp
```
"""
    ensure_dir(scope_out_dir)
    with open(os.path.join(scope_out_dir, 'GODOT_SCOPE_BINOCULARS_GUIDE.md'), 'w', encoding='utf-8') as f:
        f.write(guide)


# ---------------------------------------------------------------------------
# 3. Cubemap -> Equirectangular Panorama Converter (NumPy Vectorized)
# ---------------------------------------------------------------------------
def decode_cubemap_faces(obj, env):
    """Returns list of 6 RGBA PIL images [+X, -X, +Y, -Y, +Z, -Z] OR [single_equirect]."""
    d = obj.read()
    w, h = d.m_Width, d.m_Height
    img_count = getattr(d, 'm_ImageCount', 1)
    fmt = d.m_TextureFormat
    raw = d.get_image_data() if hasattr(d, 'get_image_data') else getattr(d, 'image_data', b'')
    if not raw:
        return []

    if img_count <= 1:
        try:
            im = d.image
            return [im.convert('RGBA')] if im else []
        except Exception:
            return []

    # Each of 6 faces has equal stride in raw (includes mipmaps if mipCount > 1)
    face_stride = len(raw) // img_count
    ver = getattr(getattr(d, 'object_reader', None), 'version', (6000, 3, 5, 2))
    plat = getattr(getattr(d, 'object_reader', None), 'platform', getattr(obj.assets_file, 'target_platform', 13))
    pblob = getattr(d, 'm_PlatformBlob', None)

    faces = []
    for fi in range(img_count):
        f_bytes = raw[fi * face_stride : (fi + 1) * face_stride]
        try:
            # Cubemap faces in Unity GPU layout are stored top-down (flip=False -> sky at py=0, ground at py=h-1)
            im = Texture2DConverter.parse_image_data(f_bytes, w, h, fmt, ver, plat, pblob, False)
            faces.append(im.convert('RGBA'))
        except Exception as e:
            print(f'[cubemap] Face {fi} decode err for {d.m_Name} (fmt={fmt}): {e}', flush=True)
            return []
    return faces


def cubemap_to_equirectangular(faces, out_w=2048, out_h=1024):
    """Converts 6 cubemap faces [+X, -X, +Y, -Y, +Z, -Z] -> Equirectangular Panorama PIL Image."""
    if len(faces) == 1:
        return faces[0].resize((out_w, out_h), Image.Resampling.LANCZOS)
    if len(faces) != 6:
        return None

    face_arrs = [np.asarray(f.convert('RGB'), dtype=np.uint8) for f in faces]
    fw, fh = faces[0].size

    # Normalized equirectangular grid
    jj, ii = np.meshgrid(np.arange(out_h, dtype=np.float32), np.arange(out_w, dtype=np.float32), indexing='ij')
    lon = (ii / out_w - 0.5) * (2.0 * np.pi)  # -pi .. pi
    lat = (0.5 - jj / out_h) * np.pi          # +pi/2 .. -pi/2

    cos_lat = np.cos(lat)
    dx = cos_lat * np.sin(lon)
    dy = np.sin(lat)
    dz = cos_lat * np.cos(lon)

    ax, ay, az = np.abs(dx), np.abs(dy), np.abs(dz)
    out = np.zeros((out_h, out_w, 3), dtype=np.uint8)

    # Masks per face: 0:+X, 1:-X, 2:+Y, 3:-Y, 4:+Z, 5:-Z
    masks = [
        (ax >= ay) & (ax >= az) & (dx > 0),  # +X
        (ax >= ay) & (ax >= az) & (dx <= 0), # -X
        (ay >= ax) & (ay >= az) & (dy > 0),  # +Y
        (ay >= ax) & (ay >= az) & (dy <= 0), # -Y
        (az >= ax) & (az >= ay) & (dz > 0),  # +Z
        (az >= ax) & (az >= ay) & (dz <= 0), # -Z
    ]
    # Standard Unity cubemap UV mapping computed only inside each face mask (zero div-by-zero!)
    uv_fns = [
        lambda m: (-dz[m] / ax[m], -dy[m] / ax[m]),  # +X
        lambda m: (dz[m] / ax[m], -dy[m] / ax[m]),   # -X
        lambda m: (dx[m] / ay[m], dz[m] / ay[m]),    # +Y
        lambda m: (dx[m] / ay[m], -dz[m] / ay[m]),   # -Y
        lambda m: (dx[m] / az[m], -dy[m] / az[m]),   # +Z
        lambda m: (-dx[m] / az[m], -dy[m] / az[m]),  # -Z
    ]

    for idx in range(6):
        m = masks[idx]
        if not np.any(m):
            continue
        u, v = uv_fns[idx](m)
        px = np.clip(((u + 1.0) * 0.5 * (fw - 1)).round().astype(np.int32), 0, fw - 1)
        py = np.clip(((v + 1.0) * 0.5 * (fh - 1)).round().astype(np.int32), 0, fh - 1)
        out[m] = face_arrs[idx][py, px]

    return Image.fromarray(out, mode='RGB')


# ---------------------------------------------------------------------------
# 4. Classification & Routing Rules
# ---------------------------------------------------------------------------
def classify_bundle_or_name(source_tag: str, name: str, cls_name: str):
    nl = (name or '').lower()
    st = (source_tag or '').lower()

    # Reticles, scopes, sights, binoculars
    if any(k in nl for k in ('scope', 'crosshair', 'sight', 'chevron', 'duplex', 'marksman', 'mildot', 'germanalt', 'rangefinder', 'binocular', 'hawkeye', 'vignette', 'hitmark', 'suppressor', 'muzzlebrake', 'reticle', 'circle3pxdot', 'crosscircle', 'inhale', 'exhale', 'heavybreathing', 'bullettime', 'aimstart', 'aimend')):
        return '05_Scope_And_Binoculars_System'

    # Distant mountains, canyon walls, rocks
    if any(k in nl for k in ('backgroundmountain', 'mountain_background', 'backgroundplane', 'canyonwall', 'canyonridge', 'walltree', 'treewall')):
        return '02_Trees_Rocks_And_Mountains/distant_mountains'
    if any(k in nl for k in ('mountainrock', 'rock0_', 'rock1_', 'rock2_', 'rock6_', 'bigrock', 'flat_rock', 'rockdetail', 'rockdecoration', 'rock_')):
        return '02_Trees_Rocks_And_Mountains/rocks'

    # Trees
    if any(k in nl for k in ('beech', 'pine', 'spruce', 'oak', 'sycamore', 'juniper', 'cactus', 'deserttree', 'acacia', 'tree01', 'treewall', 'treeshadow')):
        return '02_Trees_Rocks_And_Mountains/trees'

    # Grass / ground / terrain (avoid matching 'sandal', 'weapon', etc.)
    if any(k in nl for k in ('terrain', 'grass', 'soil', 'mud', 'snow_1', 'alaskasnow', 'desertrock', 'rockcliff', 'landscapestamp', 'tidal_pools', 'ground_', 'desertsand')) or nl == 'sand':
        return '01_Map_Terrain_And_Ground'

    # Weather & sky (avoid matching 'ambient_occlusion')
    if any(k in nl for k in ('sky', 'cubemap', 'equirect', 'sunset', 'overcast', 'cloud', 'haze', 'rain', 'snow', 'fog', 'wind', 'ambience', 'ambince', 'ambient audio', 'cedar_bridge', 'rocky_ridge')):
        return '03_Skyboxes_And_Weather'

    # Controls & HUD Buttons (Sprites & UI audio only!)
    if cls_name == 'Sprite' and ('sharedassets1' in st or 'sharedassets2' in st or 'sharedassets6' in st or any(k in nl for k in ('atlas_', 'joystick', 'button', 'btn_', 'compass', 'circleoutline', 'icon_'))):
        if 'sharedassets2' in st or any(k in nl for k in ('atlas_', 'joystick', 'compass', 'buttonround5', 'btn_close')):
            return '04_Controls_And_HUD_Buttons/gameplay_controls'
        return '04_Controls_And_HUD_Buttons/menu_ui_buttons'
    if cls_name == 'Sprite':
        return '04_Controls_And_HUD_Buttons/other_sprites'

    if 'environment' in st:
        return '02_Trees_Rocks_And_Mountains/other_env'
    if 'weaponmods' in st:
        return '05_Scope_And_Binoculars_System'
    if 'weapons' in st or any(k in nl for k in ('cv47', 'mk18', 'scar20', 'remington', 'ssg69', 'marlin', 'mossberg', 'deserteagle', 'smg5', 'huntingbow', 'wpnt_', 'sniper02', 'shotgun')):
        return '06_Bonus_Weapons_3D'
    if 'animals' in st or 'miscart' in st:
        return '07_Bonus_Animals_3D'
    if 'farm' in st or 'vehicles' in st or 'craftitems' in st:
        return '08_Bonus_Buildings_Farm_Vehicles'
    if 'clothes' in st or 'decals' in st:
        return '09_Bonus_Clothes_And_Decals'
    if cls_name == 'AudioClip':
        if any(k in nl for k in ('footstep', 'ui', 'click', 'error', 'success', 'beep', 'coin', 'swoosh')):
            return '04_Controls_And_HUD_Buttons/ui_audio'
        return '08_Bonus_Buildings_Farm_Vehicles/audio'
    if any(k in nl for k in ('joystick', 'button', 'btn_', 'atlas_', 'hud', 'ui_')):
        return '04_Controls_And_HUD_Buttons/misc_ui_textures'
    return '09_Bonus_Misc_Scene_Assets'


# ---------------------------------------------------------------------------
# 5. Export Helpers (OBJ -> GLB, Terrains, Contact Sheets)
# ---------------------------------------------------------------------------
def parse_obj_to_trimesh(obj_text: str, tex_img: Image.Image = None):
    """Loads OBJ text into trimesh and attaches PBR texture if UVs + image exist."""
    try:
        mesh = trimesh.load(io.StringIO(obj_text), file_type='obj', force='mesh', process=False)
        if isinstance(mesh, trimesh.Scene):
            geos = list(mesh.geometry.values())
            if not geos:
                return None
            mesh = trimesh.util.concatenate(geos)
        if tex_img is not None and hasattr(mesh.visual, 'uv') and mesh.visual.uv is not None and len(mesh.visual.uv) > 0:
            im = tex_img.convert('RGBA')
            if max(im.size) > 1024:
                im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            mat = trimesh.visual.material.PBRMaterial(baseColorTexture=im, alphaMode='MASK', alphaCutoff=0.45)
            mesh.visual = trimesh.visual.TextureVisuals(uv=mesh.visual.uv, material=mat)
        return mesh
    except Exception:
        return None


def make_contact_sheet(image_paths, out_path, title='', cols=5, cell_w=280, cell_h=240):
    if not image_paths:
        return
    items = image_paths[:45]
    rows = (len(items) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * cell_w, rows * cell_h + 44), (24, 28, 38))
    dr = ImageDraw.Draw(sheet)
    dr.text((14, 12), f'{title} (showing {len(items)} of {len(image_paths)})', fill=(235, 240, 255))
    for idx, p in enumerate(items):
        r, c = divmod(idx, cols)
        x0, y0 = c * cell_w, r * cell_h + 44
        dr.rectangle([x0 + 4, y0 + 4, x0 + cell_w - 4, y0 + cell_h - 4], outline=(65, 74, 96), width=2)
        try:
            im = Image.open(p).convert('RGBA')
            sc = min((cell_w - 24) / max(1, im.width), (cell_h - 46) / max(1, im.height))
            nw, nh = max(1, int(im.width * sc)), max(1, int(im.height * sc))
            im_r = im.resize((nw, nh), Image.Resampling.LANCZOS)
            bg = Image.new('RGBA', (nw, nh), (40, 46, 62, 255))
            bg.paste(im_r, (0, 0), im_r)
            sheet.paste(bg.convert('RGB'), (x0 + (cell_w - nw) // 2, y0 + 8 + (cell_h - 38 - nh) // 2))
        except Exception:
            pass
        lbl = os.path.basename(p)[:30]
        dr.text((x0 + 10, y0 + cell_h - 24), lbl, fill=(210, 220, 235))
    ensure_dir(os.path.dirname(out_path))
    sheet.save(out_path)


# ---------------------------------------------------------------------------
# 6. Main Extraction Routine
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--dumper', default='')
    args = ap.parse_args()

    work_dir = os.path.abspath('work_extract')
    ensure_dir(work_dir)
    ensure_dir(args.out)

    data_dir, bundles_dir, il2cpp_path = unpack_inputs(args.input, work_dir)
    scope_dir = os.path.join(args.out, '05_Scope_And_Binoculars_System')
    run_il2cpp_dumper(il2cpp_path, data_dir, args.dumper, scope_dir)
    write_godot_guide(scope_dir)

    print('[UnityPy] Loading Data & AssetBundles ...', flush=True)
    load_targets = []
    if os.path.exists(data_dir):
        load_targets.append(data_dir)
    if os.path.exists(bundles_dir):
        for fn in sorted(os.listdir(bundles_dir)):
            if fn.endswith('.bundle'):
                load_targets.append(os.path.join(bundles_dir, fn))

    env = UnityPy.load(*load_targets)
    print('[UnityPy] Loaded files:', len(env.files), flush=True)

    # Caches
    tex_cache = {}  # (assets_file_id, path_id) -> (name, PIL.Image)
    mat_tex_cache = {}  # (assets_file_id, path_id) -> (mat_name, main_tex_key)
    counts = defaultdict(int)
    exported_tex_names = set()
    exported_spr_names = set()
    exported_audio_names = set()

    def obj_key(obj):
        return (id(obj.assets_file), obj.path_id)

    def resolve_pptr(pptr):
        if not pptr or getattr(pptr, 'm_PathID', 0) == 0:
            return None
        try:
            return pptr.deref()
        except Exception:
            return None

    def get_texture(obj):
        k = obj_key(obj)
        if k in tex_cache:
            return tex_cache[k]
        if len(tex_cache) >= 48:
            tex_cache.clear()
            gc.collect()
        try:
            d = obj.read()
            nm = d.m_Name or f'tex_{obj.path_id}'
            im = d.image
            if im is not None:
                im = im.convert('RGBA')
            tex_cache[k] = (nm, im)
            return nm, im
        except Exception:
            tex_cache[k] = (f'err_{obj.path_id}', None)
            return tex_cache[k]

    # Pass 1: Decode Cubemaps (Skyboxes), Sprites (Controls/Scope Reticles), AudioClips, TerrainLayers, TerrainData
    sky_cam_faces = {}  # for Haze_DiffuseLowSunGreen_Cam_0..5
    preview_buckets = defaultdict(list)

    exported_sky_names = set()

    def get_src_tag(obj):
        af = obj.assets_file
        p = getattr(af, 'parent', None)
        pn = getattr(p, 'name', '') if p else ''
        an = getattr(af, 'name', '') or ''
        return f'{pn} {an}'.strip()

    all_objs = list(env.objects)
    print(f'[UnityPy] Total objects discovered: {len(all_objs)}', flush=True)

    for obj in all_objs:
        tname = obj.type.name
        src_tag = get_src_tag(obj)

        if tname == 'Cubemap':
            try:
                d = obj.read()
                nm = safe_name(d.m_Name or f'cubemap_{obj.path_id}')
                if nm in exported_sky_names:
                    continue
                faces = decode_cubemap_faces(obj, env)
                if faces:
                    sky_dir = os.path.join(args.out, '03_Skyboxes_And_Weather', 'skyboxes_panorama_godot')
                    faces_dir = os.path.join(args.out, '03_Skyboxes_And_Weather', 'cubemap_6faces', nm)
                    if len(faces) == 6:
                        face_labels = ['posX_right', 'negX_left', 'posY_up', 'negY_down', 'posZ_front', 'negZ_back']
                        for fl, fim in zip(face_labels, faces):
                            save_png(fim, os.path.join(faces_dir, f'{fl}.png'))
                    pano = cubemap_to_equirectangular(faces, 2048, 1024)
                    if pano is not None:
                        pp = os.path.join(sky_dir, f'{nm}_panorama.png')
                        save_png(pano, pp)
                        exported_sky_names.add(nm)
                        preview_buckets['skyboxes'].append(pp)
                        counts['skyboxes'] += 1
            except Exception as e:
                print(f'[cubemap] err: {e}', flush=True)

        elif tname == 'Sprite':
            try:
                d = obj.read()
                nm = safe_name(d.m_Name or f'sprite_{obj.path_id}')
                sub = classify_bundle_or_name(src_tag, nm, 'Sprite')
                key = (sub, nm)
                if key in exported_spr_names:
                    continue
                im = d.image
                if im is not None:
                    out_p = os.path.join(args.out, sub, f'{nm}.png')
                    save_png(im.convert('RGBA'), out_p)
                    exported_spr_names.add(key)
                    counts[f'sprite:{sub}'] += 1
                    if 'Controls' in sub:
                        preview_buckets['controls'].append(out_p)
                    elif 'Scope' in sub:
                        preview_buckets['reticles'].append(out_p)
            except Exception:
                pass

        elif tname == 'AudioClip':
            try:
                d = obj.read()
                nm = safe_name(d.m_Name or f'audio_{obj.path_id}')
                sub = classify_bundle_or_name(src_tag, nm, 'AudioClip')
                if 'weather' in sub.lower() or 'skybox' in sub.lower():
                    adir = os.path.join(args.out, '03_Skyboxes_And_Weather', 'weather_audio')
                elif 'scope' in sub.lower():
                    adir = os.path.join(args.out, '05_Scope_And_Binoculars_System', 'audio')
                elif 'controls' in sub.lower():
                    adir = os.path.join(args.out, '04_Controls_And_HUD_Buttons', 'ui_audio')
                else:
                    adir = os.path.join(args.out, sub.split('/')[0], 'audio')
                if nm in exported_audio_names:
                    continue
                samples = d.samples
                if samples:
                    ensure_dir(adir)
                    for fn, wav_bytes in samples.items():
                        ext = os.path.splitext(fn)[1] or '.wav'
                        with open(os.path.join(adir, f'{nm}{ext}'), 'wb') as f:
                            f.write(wav_bytes)
                    exported_audio_names.add(nm)
                    counts['audio'] += 1
            except Exception:
                pass

        elif tname == 'TerrainLayer':
            try:
                d = obj.read()
                nm = safe_name(d.m_Name or f'layer_{obj.path_id}')
                gdir = os.path.join(args.out, '01_Map_Terrain_And_Ground', 'ground_textures')
                ensure_dir(gdir)
                info = {'name': nm, 'tileSize': [getattr(d.m_TileSize, 'x', 0), getattr(d.m_TileSize, 'y', 0)] if hasattr(d, 'm_TileSize') else []}
                for attr, suf in [('m_DiffuseTexture', 'albedo'), ('m_NormalMapTexture', 'normal'), ('m_MaskMapTexture', 'mask')]:
                    tobj = resolve_pptr(getattr(d, attr, None))
                    if tobj:
                        tnm, tim = get_texture(tobj)
                        if tim is not None:
                            tp = os.path.join(gdir, f'{nm}_{suf}_{safe_name(tnm)}.png')
                            save_png(tim, tp)
                            info[suf] = os.path.basename(tp)
                            if suf == 'albedo':
                                preview_buckets['ground'].append(tp)
                with open(os.path.join(gdir, f'{nm}_layer.json'), 'w') as f:
                    json.dump(info, f, indent=2)
                counts['terrain_layers'] += 1
            except Exception as e:
                print(f'[terrain_layer] err: {e}', flush=True)

        elif tname == 'TerrainData':
            try:
                d = obj.read()
                nm = safe_name(d.m_Name or f'terrain_{obj.path_id}')
                tdir = os.path.join(args.out, '01_Map_Terrain_And_Ground', 'terrains', nm)
                ensure_dir(tdir)
                hm = getattr(d, 'm_Heightmap', None)
                meta = {'name': nm}
                if hm is not None and hasattr(hm, 'm_Heights'):
                    heights = np.array(hm.m_Heights, dtype=np.uint16)
                    res = getattr(hm, 'm_Resolution', int(math.isqrt(len(heights))))
                    heights_2d = heights.reshape((res, res))
                    # Unity heights range 0..32766; rescale cleanly to 0..65535 for Godot 16-bit PNG
                    hmax = max(1, int(heights_2d.max()))
                    norm16 = np.clip((heights_2d.astype(np.float32) / 32766.0) * 65535.0, 0, 65535).astype(np.uint16)
                    # Flip vertically so top=north matches Unity terrain orientation
                    Image.frombytes('I;16', (res, res), np.ascontiguousarray(np.flipud(norm16)).tobytes()).save(os.path.join(tdir, f'{nm}_heightmap_16bit.png'))
                    norm16.tofile(os.path.join(tdir, f'{nm}_heightmap.r16'))

                    # Export 8-bit preview for contact sheet
                    prev8 = ((heights_2d.astype(np.float32) / hmax) * 255.0).astype(np.uint8)
                    prev_p = os.path.join(tdir, f'{nm}_height_preview.png')
                    Image.frombytes('L', (res, res), np.ascontiguousarray(np.flipud(prev8)).tobytes()).save(prev_p)
                    preview_buckets['terrains'].append(prev_p)

                    scale = getattr(hm, 'm_Scale', None)
                    sx = float(getattr(scale, 'x', 1.0)) * (res - 1) if scale else 1000.0
                    sy = float(getattr(scale, 'y', 600.0)) if scale else 600.0
                    sz = float(getattr(scale, 'z', 1.0)) * (res - 1) if scale else 1000.0
                    meta['resolution'] = res
                    meta['world_size_meters'] = [round(sx, 2), round(sy, 2), round(sz, 2)]

                    # Build ready-to-drop 3D GLB mesh (downsample if res > 257)
                    step = 2 if res > 257 else 1
                    sub_h = heights_2d[::step, ::step].astype(np.float32) / 32766.0 * sy
                    rows, cols = sub_h.shape
                    xs = np.linspace(0, sx, cols, dtype=np.float32)
                    zs = np.linspace(0, sz, rows, dtype=np.float32)
                    gx, gz = np.meshgrid(xs, zs)
                    verts = np.stack([gx.ravel(), sub_h.ravel(), gz.ravel()], axis=1)
                    i0 = np.arange(rows - 1)[:, None] * cols + np.arange(cols - 1)[None, :]
                    i0 = i0.ravel()
                    t1 = np.stack([i0, i0 + cols, i0 + 1], axis=1)
                    t2 = np.stack([i0 + 1, i0 + cols, i0 + cols + 1], axis=1)
                    faces = np.vstack([t1, t2])
                    tmesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
                    tmesh.export(os.path.join(tdir, f'{nm}_mesh.glb'))

                splat = getattr(d, 'm_SplatDatabase', None)
                if splat is not None:
                    alphas = getattr(splat, 'm_AlphaTextures', []) or []
                    for ai, apptr in enumerate(alphas):
                        aobj = resolve_pptr(apptr)
                        if aobj:
                            _, aim = get_texture(aobj)
                            if aim is not None:
                                save_png(aim, os.path.join(tdir, f'{nm}_splatmap_{ai}.png'))
                    layers = getattr(splat, 'm_TerrainLayers', []) or []
                    layer_names = []
                    for lp in layers:
                        lo = resolve_pptr(lp)
                        if lo:
                            try:
                                layer_names.append(lo.read().m_Name)
                            except Exception:
                                pass
                    meta['terrain_layers'] = layer_names

                det = getattr(d, 'm_DetailDatabase', None)
                if det is not None:
                    protos = []
                    for tp in (getattr(det, 'm_TreePrototypes', []) or []):
                        pobj = resolve_pptr(getattr(tp, 'prefab', None))
                        pnm = pobj.read().m_Name if pobj else 'tree'
                        protos.append(pnm)
                    meta['tree_prototypes'] = protos
                    insts = []
                    for ti in (getattr(det, 'm_TreeInstances', []) or [])[:25000]:
                        pos = getattr(ti, 'position', None)
                        if pos:
                            insts.append({
                                'p': int(getattr(ti, 'prototypeIndex', 0)),
                                'pos': [round(float(pos.x), 4), round(float(pos.y), 4), round(float(pos.z), 4)],
                                'rot': round(float(getattr(ti, 'rotation', 0.0)), 3),
                                'ws': round(float(getattr(ti, 'widthScale', 1.0)), 2),
                                'hs': round(float(getattr(ti, 'heightScale', 1.0)), 2),
                            })
                    meta['tree_instances_count'] = len(insts)
                    with open(os.path.join(tdir, f'{nm}_trees.json'), 'w') as f:
                        json.dump({'prototypes': protos, 'instances': insts}, f)

                with open(os.path.join(tdir, f'{nm}_terrain_info.json'), 'w') as f:
                    json.dump(meta, f, indent=2)
                counts['terrains'] += 1
            except Exception as e:
                print(f'[terrain] err: {e}', flush=True)

    # Pass 2: Export key Texture2Ds (Scope Reticles, Ground, Grass, Weather, Mountains/Trees, Skybox 6-cam faces)
    for obj in all_objs:
        if obj.type.name != 'Texture2D':
            continue
        src_tag = get_src_tag(obj)
        try:
            d = obj.read()
            nm = safe_name(d.m_Name or f'tex_{obj.path_id}')
        except Exception:
            continue

        # Collect 6 faces for Haze_DiffuseLowSunGreen_Cam_0..5
        if nm.startswith('Haze_DiffuseLowSunGreen_Cam_'):
            _, im = get_texture(obj)
            if im is not None:
                sky_cam_faces[nm] = im
            continue

        sub = classify_bundle_or_name(src_tag, nm, 'Texture2D')
        # Export standalone textures for core categories (Map, Grass, Weather, Controls, Scopes)
        is_core = sub.startswith(('01_', '02_', '03_', '04_', '05_'))
        if not is_core:
            continue
        if (sub, nm) in exported_tex_names:
            continue
        _, im = get_texture(obj)
        if im is None:
            continue

        if sub == '01_Map_Terrain_And_Ground':
            folder = 'grass_and_foliage' if any(k in nm.lower() for k in ('grass', 'frond', 'pinebranch', 'leaves')) else 'ground_textures'
            out_p = os.path.join(args.out, sub, folder, f'{nm}.png')
            preview_buckets['ground'].append(out_p)
        elif sub == '03_Skyboxes_And_Weather':
            out_p = os.path.join(args.out, sub, 'weather_vfx', f'{nm}.png')
            preview_buckets['weather'].append(out_p)
        elif sub == '05_Scope_And_Binoculars_System':
            out_p = os.path.join(args.out, sub, 'reticles_and_binoculars', f'{nm}.png')
            preview_buckets['reticles'].append(out_p)
        else:
            out_p = os.path.join(args.out, sub, 'textures', f'{nm}.png')
        save_png(im, out_p)
        exported_tex_names.add((sub, nm))
        counts[f'tex:{sub}'] += 1

    # Stitch Haze_DiffuseLowSunGreen_Cam_0..5 if found
    if len(sky_cam_faces) >= 6:
        ordered = []
        for prefix in ['Cam_3_Right-X', 'Cam_2_Left+X', 'Cam_4_Up+Y', 'Cam_5_Down-Y', 'Cam_0_Front+Z', 'Cam_1_Back-Z']:
            hit = [v for k, v in sky_cam_faces.items() if prefix in k]
            if hit:
                ordered.append(hit[0])
        if len(ordered) == 6:
            pano = cubemap_to_equirectangular(ordered, 2048, 1024)
            if pano is not None:
                pp = os.path.join(args.out, '03_Skyboxes_And_Weather', 'skyboxes_panorama_godot', 'Haze_DiffuseLowSunGreen_panorama.png')
                save_png(pano, pp)
                preview_buckets['skyboxes'].append(pp)
                counts['skyboxes'] += 1

    # Pass 3: Export 3D Prefabs & Meshes (Textured GLB + OBJ) from AssetBundles
    def get_mat_albedo(mat_obj):
        if not mat_obj:
            return None
        mk = obj_key(mat_obj)
        if mk in mat_tex_cache:
            return mat_tex_cache[mk]
        try:
            md = mat_obj.read()
            sp = getattr(md, 'm_SavedProperties', None)
            texs = getattr(sp, 'm_TexEnvs', {}) if sp else {}
            if isinstance(texs, list):
                tex_dict = {}
                for item in texs:
                    if isinstance(item, (tuple, list)) and len(item) == 2:
                        tex_dict[item[0]] = item[1]
            elif isinstance(texs, dict):
                tex_dict = texs
            else:
                tex_dict = {}
            chosen = None
            for slot in ('_BaseMap', '_MainTex', '_Albedo', '_Diffuse'):
                if slot in tex_dict:
                    te = tex_dict[slot]
                    tp = resolve_pptr(getattr(te, 'm_Texture', None) if hasattr(te, 'm_Texture') else (te.get('m_Texture') if isinstance(te, dict) else None))
                    if tp:
                        _, tim = get_texture(tp)
                        if tim is not None:
                            chosen = tim
                            break
            if chosen is None:
                for _, te in tex_dict.items():
                    tp = resolve_pptr(getattr(te, 'm_Texture', None) if hasattr(te, 'm_Texture') else (te.get('m_Texture') if isinstance(te, dict) else None))
                    if tp:
                        _, tim = get_texture(tp)
                        if tim is not None:
                            chosen = tim
                            break
            mat_tex_cache[mk] = chosen
            return chosen
        except Exception:
            mat_tex_cache[mk] = None
            return None

    # Gather container asset names from AssetBundles so we export cleanly named Prefabs!
    prefab_candidates = []
    seen_meshes = set()
    for obj in all_objs:
        if obj.type.name == 'AssetBundle':
            src_tag = get_src_tag(obj)
            try:
                abd = obj.read()
                cont = getattr(abd, 'm_Container', []) or []
                items = cont.items() if isinstance(cont, dict) else cont
                for cname, ainfo in items:
                    asset = resolve_pptr(getattr(ainfo, 'asset', None))
                    if asset and asset.type.name == 'GameObject' and str(cname).lower().endswith('.prefab'):
                        prefab_candidates.append((cname, asset, src_tag))
            except Exception:
                pass

    print(f'[3D] Found {len(prefab_candidates)} prefab containers to export ...', flush=True)

    def collect_mesh_nodes(go_obj, mat_accum=np.eye(4), out_nodes=None, depth=0, visited=None, max_nodes=60):
        if out_nodes is None:
            out_nodes = []
        if visited is None:
            visited = set()
        if depth > 12 or go_obj is None or len(out_nodes) >= max_nodes:
            return out_nodes
        gk = obj_key(go_obj)
        if gk in visited:
            return out_nodes
        visited.add(gk)
        try:
            god = go_obj.read()
            nm = god.m_Name or ''
        except Exception:
            return out_nodes
        if any(nm.endswith(s) for s in ('_LOD2', '_LOD3', '_LOD4')) or 'Collider' in nm:
            return out_nodes

        tr_obj = None
        mf_obj = None
        mr_obj = None
        smr_obj = None
        for comp_ref in (getattr(god, 'm_Component', []) or []):
            comp = resolve_pptr(getattr(comp_ref, 'component', comp_ref))
            if not comp:
                continue
            ct = comp.type.name
            if ct == 'Transform':
                tr_obj = comp
            elif ct == 'MeshFilter':
                mf_obj = comp
            elif ct == 'MeshRenderer':
                mr_obj = comp
            elif ct == 'SkinnedMeshRenderer':
                smr_obj = comp

        cur_mat = mat_accum
        children = []
        if tr_obj:
            try:
                td = tr_obj.read()
                lp = td.m_LocalPosition
                lr = td.m_LocalRotation
                ls = td.m_LocalScale
                T = trimesh.transformations.translation_matrix([lp.x, lp.y, lp.z])
                R = trimesh.transformations.quaternion_matrix([lr.w, lr.x, lr.y, lr.z])
                S = np.diag([ls.x, ls.y, ls.z, 1.0])
                cur_mat = mat_accum @ T @ R @ S
                children = [resolve_pptr(c) for c in (getattr(td, 'm_Children', []) or [])]
            except Exception:
                pass

        mesh_ref = None
        mats = []
        if mf_obj and mr_obj:
            try:
                mesh_ref = resolve_pptr(mf_obj.read().m_Mesh)
                mats = [resolve_pptr(m) for m in (mr_obj.read().m_Materials or [])]
            except Exception:
                pass
        elif smr_obj:
            try:
                sd = smr_obj.read()
                mesh_ref = resolve_pptr(sd.m_Mesh)
                mats = [resolve_pptr(m) for m in (sd.m_Materials or [])]
            except Exception:
                pass

        if mesh_ref and mesh_ref.type.name == 'Mesh':
            out_nodes.append((nm, mesh_ref, mats, cur_mat))

        for ctr in children:
            if len(out_nodes) >= max_nodes:
                break
            if ctr:
                try:
                    cgo = resolve_pptr(ctr.read().m_GameObject)
                    collect_mesh_nodes(cgo, cur_mat, out_nodes, depth + 1, visited, max_nodes)
                except Exception:
                    pass
        return out_nodes

    exported_prefabs = set()
    tex_cache.clear()
    gc.collect()
    for p_idx, (cname, root_go, src_tag) in enumerate(prefab_candidates):
        pname = safe_name(os.path.splitext(os.path.basename(cname))[0])
        if pname in exported_prefabs:
            continue
        # Skip massive whole-biome scene containers (their terrain, trees & rocks are exported individually)
        if pname.endswith('Biome') or pname in ('AI',):
            continue
        sub = classify_bundle_or_name(src_tag, pname, 'GameObject')
        if sub.startswith('05_'):
            model_dir = os.path.join(args.out, sub, '3d_scopes_and_mods')
        else:
            model_dir = os.path.join(args.out, sub, 'models_3d')

        nodes = collect_mesh_nodes(root_go)
        if not nodes:
            continue

        scene = trimesh.Scene()
        obj_parts = []
        for idx, (nname, mesh_obj, mats, xform) in enumerate(nodes):
            try:
                seen_meshes.add(obj_key(mesh_obj))
                md = mesh_obj.read()
                obj_txt = md.export()
                if not obj_txt or 'v ' not in obj_txt:
                    continue
                tex_img = get_mat_albedo(mats[0]) if mats else None
                tm = parse_obj_to_trimesh(obj_txt, tex_img)
                if tm is not None:
                    scene.add_geometry(tm, node_name=f'{pname}_{idx}', transform=xform)
                obj_parts.append((idx, obj_txt, tex_img))
            except Exception:
                pass

        if scene.geometry:
            ensure_dir(model_dir)
            glb_p = os.path.join(model_dir, f'{pname}.glb')
            try:
                scene.export(glb_p)
                counts[f'glb:{sub}'] += 1
            except Exception:
                pass
            if obj_parts:
                obj_dir = os.path.join(model_dir, 'obj_files')
                ensure_dir(obj_dir)
                with open(os.path.join(obj_dir, f'{pname}.obj'), 'w') as f:
                    f.write(obj_parts[0][1])
                if obj_parts[0][2] is not None:
                    save_png(obj_parts[0][2], os.path.join(obj_dir, f'{pname}_albedo.png'))
            exported_prefabs.add(pname)
        if (p_idx + 1) % 25 == 0:
            print(f'[3D] Processed {p_idx+1}/{len(prefab_candidates)} prefabs (exported={len(exported_prefabs)})', flush=True)
            gc.collect()

    # Export any remaining standalone Mesh in environment / weaponmods (not covered by prefabs)
    for obj in all_objs:
        if obj.type.name != 'Mesh' or obj_key(obj) in seen_meshes:
            continue
        src_tag = get_src_tag(obj)
        try:
            md = obj.read()
            nm = safe_name(md.m_Name or f'mesh_{obj.path_id}')
            sub = classify_bundle_or_name(src_tag, nm, 'Mesh')
            if not sub.startswith(('01_', '02_', '03_', '05_')):
                continue
            obj_txt = md.export()
            if not obj_txt or 'v ' not in obj_txt:
                continue
            tm = parse_obj_to_trimesh(obj_txt, None)
            if tm is not None:
                mdir = os.path.join(args.out, sub, 'standalone_meshes')
                ensure_dir(mdir)
                tm.export(os.path.join(mdir, f'{nm}.glb'))
                with open(os.path.join(mdir, f'{nm}.obj'), 'w') as f:
                    f.write(obj_txt)
                counts[f'mesh:{sub}'] += 1
        except Exception:
            pass

    # Pass 4: Generate Visual Previews & Inventory
    prev_dir = os.path.join(args.out, '_PREVIEWS')
    ensure_dir(prev_dir)
    make_contact_sheet(sorted(preview_buckets['controls']), os.path.join(prev_dir, 'preview_controls_buttons.png'), 'Screen Controls & HUD Buttons')
    make_contact_sheet(sorted(preview_buckets['reticles']), os.path.join(prev_dir, 'preview_scopes_binoculars.png'), 'Scope Reticles & Binoculars HUD')
    make_contact_sheet(sorted(preview_buckets['skyboxes']), os.path.join(prev_dir, 'preview_skyboxes.png'), 'Skyboxes (Equirectangular)')
    make_contact_sheet(sorted(preview_buckets['ground']), os.path.join(prev_dir, 'preview_ground_grass.png'), 'Ground & Grass Textures')
    make_contact_sheet(sorted(preview_buckets['terrains']), os.path.join(prev_dir, 'preview_terrains.png'), 'Terrain Heightmaps')
    make_contact_sheet(sorted(preview_buckets['weather']), os.path.join(prev_dir, 'preview_weather.png'), 'Weather VFX & Wind')

    inv_lines = ['# Extracted Godot-Ready Asset Packs Inventory\n']
    for k, v in sorted(counts.items()):
        inv_lines.append(f'- **{k}**: {v}')
    inv_lines.append('\n## Folder Structure')
    for root_d in sorted(os.listdir(args.out)):
        rp = os.path.join(args.out, root_d)
        if os.path.isdir(rp):
            nfiles = sum(len(fs) for _, _, fs in os.walk(rp))
            inv_lines.append(f'- `{root_d}/` ({nfiles} files)')
    with open(os.path.join(args.out, 'INVENTORY.md'), 'w') as f:
        f.write('\n'.join(inv_lines))

    print('[DONE] Counts:', dict(counts), flush=True)


if __name__ == '__main__':
    main()
