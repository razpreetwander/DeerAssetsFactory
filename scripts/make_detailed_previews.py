#!/usr/bin/env python3
"""
Detailed Preview Sheet Generator for Packs 01-04:
- Assembled 3D + Top-Down Map renders (Terrain heightmap + Splatmap textures + Trees + Sky backdrop)
- Complete ALL-items contact sheets for Ground/Grass, Skyboxes/Weather, and Screen Controls/UI
- 3D textured thumbnails for ALL Distant Mountains, Trees, and Rocks (.glb)
"""

import glob
import json
import math
import os
import zipfile
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw
import trimesh


def ensure_dir(p):
    os.makedirs(p, exist_ok=True)


def render_mesh_thumbnail(glb_path, tex_fallback_dir=None, width=360, height=280):
    """Fast pure-NumPy perspective z-buffer textured renderer for .glb scenes."""
    bg = Image.new('RGB', (width, height), (28, 34, 46))
    try:
        loaded = trimesh.load(glb_path, force='scene')
    except Exception:
        return bg

    if isinstance(loaded, trimesh.Trimesh):
        scene = trimesh.Scene(loaded)
    elif isinstance(loaded, trimesh.Scene):
        scene = loaded
    else:
        return bg

    # Collect transformed vertices, faces, UVs, textures
    all_tris = []  # (v0,v1,v2, uv0,uv1,uv2, tex_arr_or_None, base_col)
    pts_list = []

    for node_name in scene.graph.nodes_geometry:
        xform, geom_name = scene.graph[node_name]
        geom = scene.geometry.get(geom_name)
        if geom is None or len(geom.vertices) == 0 or len(geom.faces) == 0:
            continue
        verts = trimesh.transform_points(geom.vertices, xform).astype(np.float32)
        pts_list.append(verts)

        faces = geom.faces
        # Subsample only if super dense (> 9000 tris) to keep rendering crisp & fast
        if len(faces) > 9000:
            step = max(1, len(faces) // 9000)
            faces = faces[::step]

        tex_arr = None
        base_col = np.array([150, 165, 175], dtype=np.float32)
        uv = None
        vis = getattr(geom, 'visual', None)
        if vis is not None:
            uv_raw = getattr(vis, 'uv', None)
            if uv_raw is not None and len(uv_raw) == len(geom.vertices):
                uv = np.asarray(uv_raw, dtype=np.float32)
            mat = getattr(vis, 'material', None)
            if mat is not None:
                btex = getattr(mat, 'baseColorTexture', None)
                if btex is not None:
                    try:
                        # Small thumbnail texture for ultra-fast sampling
                        tim = btex.convert('RGBA')
                        if max(tim.size) > 256:
                            tim.thumbnail((256, 256), Image.Resampling.BILINEAR)
                        tex_arr = np.asarray(tim, dtype=np.uint8)
                    except Exception:
                        pass
                bc = getattr(mat, 'baseColorFactor', None)
                if bc is not None and len(bc) >= 3:
                    base_col = np.array(bc[:3], dtype=np.float32)
                    if base_col.max() <= 1.01:
                        base_col *= 255.0

        # Fallback external albedo texture if none embedded
        if tex_arr is None and tex_fallback_dir and os.path.isdir(tex_fallback_dir):
            base = os.path.splitext(os.path.basename(glb_path))[0]
            cand = os.path.join(tex_fallback_dir, f'{base}_albedo.png')
            if os.path.exists(cand):
                try:
                    tim = Image.open(cand).convert('RGBA')
                    tim.thumbnail((256, 256), Image.Resampling.BILINEAR)
                    tex_arr = np.asarray(tim, dtype=np.uint8)
                except Exception:
                    pass

        all_tris.append((verts, faces, uv, tex_arr, base_col))

    if not pts_list:
        return bg

    all_pts = np.vstack(pts_list)
    bmin, bmax = all_pts.min(axis=0), all_pts.max(axis=0)
    center = (bmin + bmax) * 0.5
    radius = float(np.linalg.norm(bmax - bmin)) * 0.5
    if radius < 1e-5:
        return bg

    # Camera rotation: yaw -35 deg, pitch 22 deg
    yaw, pitch = math.radians(-38), math.radians(22)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float32)
    Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]], dtype=np.float32)
    R = Rx @ Ry
    sun = np.array([0.45, 0.75, 0.48], dtype=np.float32)
    sun /= np.linalg.norm(sun)

    zbuf = np.full((height, width), 1e9, dtype=np.float32)
    cbuf = np.full((height, width, 3), 0, dtype=np.uint8)
    cbuf[:, :] = (28, 34, 46)

    scale = min(width, height) * 0.85 / max(1e-5, radius * 2.0)

    for verts, faces, uv, tex_arr, base_col in all_tris:
        v_norm = (verts - center)
        v_cam = v_norm @ R.T
        # Perspective slight projection
        z_cam = 2.6 * radius - v_cam[:, 2]
        z_cam = np.maximum(z_cam, 0.1 * radius)
        persp = (2.6 * radius) / z_cam
        sx = v_cam[:, 0] * persp * scale + width * 0.5
        sy = -v_cam[:, 1] * persp * scale + height * 0.54

        p0 = v_norm[faces[:, 0]]
        p1 = v_norm[faces[:, 1]]
        p2 = v_norm[faces[:, 2]]
        normals = np.cross(p1 - p0, p2 - p0)
        nlen = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = np.divide(normals, np.maximum(nlen, 1e-8))
        ndotl = np.abs(normals @ sun)
        shade = (0.42 + 0.58 * ndotl).astype(np.float32)

        x0, x1, x2 = sx[faces[:, 0]], sx[faces[:, 1]], sx[faces[:, 2]]
        y0, y1, y2 = sy[faces[:, 0]], sy[faces[:, 1]], sy[faces[:, 2]]
        z0, z1, z2 = z_cam[faces[:, 0]], z_cam[faces[:, 1]], z_cam[faces[:, 2]]

        if tex_arr is not None and uv is not None:
            th, tw = tex_arr.shape[:2]
            u0, u1, u2 = uv[faces[:, 0], 0], uv[faces[:, 1], 0], uv[faces[:, 2], 0]
            v0, v1, v2 = uv[faces[:, 0], 1], uv[faces[:, 1], 1], uv[faces[:, 2], 1]

        bx0 = np.clip(np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int32), 0, width - 1)
        bx1 = np.clip(np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int32), 0, width - 1)
        by0 = np.clip(np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int32), 0, height - 1)
        by1 = np.clip(np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int32), 0, height - 1)

        area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        valid = np.abs(area) > 0.25

        for ti in np.where(valid)[0]:
            xmin, xmax = int(bx0[ti]), int(bx1[ti])
            ymin, ymax = int(by0[ti]), int(by1[ti])
            if xmin > xmax or ymin > ymax:
                continue
            inv_a = 1.0 / area[ti]
            px = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :] + 0.5
            py = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None] + 0.5

            w0 = ((x1[ti] - px) * (y2[ti] - py) - (y1[ti] - py) * (x2[ti] - px)) * inv_a
            w1 = ((x2[ti] - px) * (y0[ti] - py) - (y2[ti] - py) * (x0[ti] - px)) * inv_a
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-3) & (w1 >= -1e-3) & (w2 >= -1e-3)
            if not np.any(inside):
                continue

            z_interp = w0 * z0[ti] + w1 * z1[ti] + w2 * z2[ti]
            sub_z = zbuf[ymin:ymax + 1, xmin:xmax + 1]
            closer = inside & (z_interp < sub_z)
            if not np.any(closer):
                continue

            if tex_arr is not None and uv is not None:
                uu = (w0[closer] * u0[ti] + w1[closer] * u1[ti] + w2[closer] * u2[ti]) % 1.0
                vv = (1.0 - (w0[closer] * v0[ti] + w1[closer] * v1[ti] + w2[closer] * v2[ti])) % 1.0
                tx = np.clip((uu * (tw - 1)).astype(np.int32), 0, tw - 1)
                ty = np.clip((vv * (th - 1)).astype(np.int32), 0, th - 1)
                samp = tex_arr[ty, tx]
                # Alpha cutout check
                opa = samp[:, 3] >= 90
                if not np.any(opa):
                    continue
                cy_idx, cx_idx = np.where(closer)
                cy_idx = cy_idx[opa] + ymin
                cx_idx = cx_idx[opa] + xmin
                zbuf[cy_idx, cx_idx] = z_interp[closer][opa]
                rgb = np.clip(samp[opa, :3].astype(np.float32) * shade[ti], 0, 255).astype(np.uint8)
                cbuf[cy_idx, cx_idx] = rgb
            else:
                cy_idx, cx_idx = np.where(closer)
                sub_z[closer] = z_interp[closer]
                rgb = np.clip(base_col * shade[ti], 0, 255).astype(np.uint8)
                cbuf[cy_idx + ymin, cx_idx + xmin] = rgb

    return Image.fromarray(cbuf, mode='RGB')


def render_assembled_terrain_pair(terrain_dir, ground_dir):
    """Builds side-by-side Top-Down Textured+Trees view and 3D Perspective Assembled view for a terrain."""
    tname = os.path.basename(terrain_dir)
    hm_p = os.path.join(terrain_dir, f'{tname}_heightmap_16bit.png')
    info_p = os.path.join(terrain_dir, f'{tname}_terrain_info.json')
    trees_p = os.path.join(terrain_dir, f'{tname}_trees.json')
    splat_p = os.path.join(terrain_dir, f'{tname}_splatmap_0.png')
    if not os.path.exists(hm_p):
        return None

    hm16 = np.asarray(Image.open(hm_p), dtype=np.float32) / 65535.0
    res = hm16.shape[0]
    info = json.load(open(info_p)) if os.path.exists(info_p) else {}
    trees = json.load(open(trees_p)) if os.path.exists(trees_p) else {'instances': []}
    layers = info.get('terrain_layers', [])
    wsize = info.get('world_size_meters', [1000, 300, 1000])

    # Load up to 4 layer colors from ground_textures if available, else realistic biome palette
    layer_rgbs = [
        np.array([76, 108, 52], dtype=np.float32),   # R: grass
        np.array([104, 84, 56], dtype=np.float32),   # G: soil
        np.array([115, 112, 108], dtype=np.float32), # B: rock/cliff
        np.array([218, 224, 232], dtype=np.float32), # A: snow/sand
    ]
    for idx, lname in enumerate(layers[:4]):
        lj = os.path.join(ground_dir, f'{lname}_layer.json')
        if os.path.exists(lj):
            try:
                ld = json.load(open(lj))
                alb = ld.get('albedo')
                if alb and os.path.exists(os.path.join(ground_dir, alb)):
                    im = Image.open(os.path.join(ground_dir, alb)).convert('RGB').resize((32, 32))
                    layer_rgbs[idx] = np.asarray(im, dtype=np.float32).mean(axis=(0, 1))
            except Exception:
                pass

    # Normalize height 0..1 cleanly so valleys & mountain ridges have crisp elevation relief
    h_min, h_max = float(hm16.min()), float(hm16.max())
    h_norm = np.clip((hm16 - h_min) / max(1e-4, h_max - h_min), 0.0, 1.0)

    # Biome-specific natural base palette
    tl = tname.lower()
    if 'arizona' in tl:
        c_low, c_mid, c_hi = np.array([168, 128, 86]), np.array([152, 98, 68]), np.array([185, 145, 112])
    elif 'alaska' in tl:
        c_low, c_mid, c_hi = np.array([82, 108, 68]), np.array([124, 126, 122]), np.array([228, 234, 244])
    else:
        c_low, c_mid, c_hi = np.array([88, 128, 64]), np.array([116, 104, 74]), np.array([196, 200, 206])

    elev_rgb = np.where(
        h_norm[:, :, None] < 0.55,
        c_low * (1.0 - h_norm[:, :, None] / 0.55) + c_mid * (h_norm[:, :, None] / 0.55),
        c_mid * (1.0 - (h_norm[:, :, None] - 0.55) / 0.45) + c_hi * ((h_norm[:, :, None] - 0.55) / 0.45),
    ).astype(np.float32)

    if os.path.exists(splat_p):
        sp = np.asarray(Image.open(splat_p).convert('RGBA').resize((res, res)), dtype=np.float32) / 255.0
        sp = np.flipud(sp)
        wsum = sp.sum(axis=2, keepdims=True)
        splat_rgb = (
            sp[:, :, 0:1] * np.maximum(layer_rgbs[0], 65.0)
            + sp[:, :, 1:2] * np.maximum(layer_rgbs[1], 75.0)
            + sp[:, :, 2:3] * np.maximum(layer_rgbs[2], 95.0)
            + sp[:, :, 3:4] * np.maximum(layer_rgbs[3], 115.0)
        ) / np.maximum(0.01, wsum)
        # Blend splat weights when valid (>0.15) with elevation biome colors
        blend = np.clip(wsum, 0.0, 1.0) * 0.65
        top_rgb = elev_rgb * (1.0 - blend) + splat_rgb * blend
    else:
        top_rgb = elev_rgb

    # Crisp north-west hillshade lighting
    gy, gx = np.gradient(h_norm * 18.0)
    nz = np.ones_like(gx)
    nlen = np.sqrt(gx * gx + gy * gy + nz * nz)
    sun = np.clip((-gx * 0.55 - gy * 0.45 + nz * 0.70) / np.maximum(nlen, 1e-5), -0.4, 1.0)
    shade = np.clip(0.68 + 0.52 * sun, 0.35, 1.35)[:, :, None]
    lit_top = np.clip(top_rgb * shade, 0, 255).astype(np.uint8)

    top_im = Image.fromarray(lit_top, mode='RGB').resize((360, 360), Image.Resampling.BILINEAR)
    dr_top = ImageDraw.Draw(top_im)
    # Draw trees on top-down view
    for inst in trees.get('instances', [])[:3500]:
        px, _, pz = inst['pos']
        ix = int(px * 359)
        iy = int((1.0 - pz) * 359)
        dr_top.ellipse([ix - 1, iy - 1, ix + 1, iy + 1], fill=(22, 62, 18))

    # Build 3D perspective terrain mesh render using solid triangles (z-buffered)
    step = max(1, res // 96)
    sub_h = h_norm[::step, ::step]
    sub_c = lit_top[::step, ::step]
    sr, sc = sub_h.shape
    xs = np.linspace(-1.0, 1.0, sc, dtype=np.float32)
    zs = np.linspace(-1.0, 1.0, sr, dtype=np.float32)
    gx3, gz3 = np.meshgrid(xs, zs)
    h_ratio = min(0.75, max(0.22, float(wsize[1]) / max(1.0, float(wsize[0])) * 1.6))
    verts = np.stack([gx3.ravel(), (sub_h.ravel() - 0.35) * h_ratio, gz3.ravel()], axis=1)

    yaw, pitch = math.radians(-35), math.radians(26)
    Ry = np.array([[math.cos(yaw), 0, math.sin(yaw)], [0, 1, 0], [-math.sin(yaw), 0, math.cos(yaw)]], dtype=np.float32)
    Rx = np.array([[1, 0, 0], [0, math.cos(pitch), -math.sin(pitch)], [0, math.sin(pitch), math.cos(pitch)]], dtype=np.float32)
    R = Rx @ Ry
    vc = verts @ R.T
    pw, ph = 420, 360
    persp = 3.2 / np.maximum(0.4, 3.2 - vc[:, 2])
    px3 = np.clip((vc[:, 0] * persp * 175 + pw * 0.5).astype(np.int32), 0, pw - 1)
    py3 = np.clip((-vc[:, 1] * persp * 175 + ph * 0.56).astype(np.int32), 0, ph - 1)

    canvas3 = np.full((ph, pw, 3), (82, 128, 178), dtype=np.uint8)
    for yy in range(ph):
        t = yy / ph
        canvas3[yy, :] = (int(72 + 88 * t), int(126 + 75 * t), int(185 + 45 * t))

    im3 = Image.fromarray(canvas3, mode='RGB')
    dr3 = ImageDraw.Draw(im3)
    cols_flat = sub_c.reshape((-1, 3))
    # Painter's algorithm quad fill back-to-front so there are zero gaps/dots!
    quads = []
    for r in range(sr - 1):
        for c in range(sc - 1):
            i0 = r * sc + c
            i1 = i0 + 1
            i2 = i0 + sc + 1
            i3 = i0 + sc
            z_avg = float(vc[i0, 2] + vc[i1, 2] + vc[i2, 2] + vc[i3, 2])
            quads.append((z_avg, i0, i1, i2, i3))
    quads.sort(key=lambda q: q[0])
    for _, i0, i1, i2, i3 in quads:
        col = tuple(int(v) for v in cols_flat[i0])
        dr3.polygon([(int(px3[i0]), int(py3[i0])), (int(px3[i1]), int(py3[i1])), (int(px3[i2]), int(py3[i2])), (int(px3[i3]), int(py3[i3]))], fill=col)

    # Overlay trees onto 3D polygon terrain
    for inst in trees.get('instances', [])[:1500]:
        nx, ny, nz = inst['pos']
        hi_r = int(np.clip((1.0 - nz) * (sr - 1), 0, sr - 1))
        hi_c = int(np.clip(nx * (sc - 1), 0, sc - 1))
        tv = np.array([nx * 2.0 - 1.0, (sub_h[hi_r, hi_c] - 0.35) * h_ratio + 0.025, (1.0 - nz) * 2.0 - 1.0], dtype=np.float32)
        tvc = tv @ R.T
        tp = 3.2 / max(0.4, 3.2 - tvc[2])
        tx = int(tvc[0] * tp * 175 + pw * 0.5)
        ty = int(-tvc[1] * tp * 175 + ph * 0.56)
        if 2 <= tx < pw - 2 and 3 <= ty < ph - 2:
            dr3.polygon([(tx, ty - 4), (tx - 2, ty + 1), (tx + 2, ty + 1)], fill=(24, 72, 20))

    card = Image.new('RGB', (800, 410), (24, 28, 38))
    card.paste(top_im, (10, 40))
    card.paste(im3, (375, 40))
    dr = ImageDraw.Draw(card)
    tcnt = len(trees.get('instances', []))
    dr.text((14, 12), f'{tname} | Size: {int(wsize[0])}x{int(wsize[2])}m (MaxH {int(wsize[1])}m) | Layers: {len(layers)} | Trees: {tcnt}', fill=(235, 245, 255))
    return card


def make_grid_sheets(items, out_prefix, title, cols=6, cell_w=240, cell_h=200, max_per_sheet=48):
    """items: list of (label, PIL_Image_or_path). Splits into pages if > max_per_sheet so NOTHING is omitted!"""
    if not items:
        return []
    out_paths = []
    pages = (len(items) + max_per_sheet - 1) // max_per_sheet
    for pi in range(pages):
        chunk = items[pi * max_per_sheet:(pi + 1) * max_per_sheet]
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * cell_w, rows * cell_h + 48), (22, 26, 36))
        dr = ImageDraw.Draw(sheet)
        ptxt = f' (Page {pi + 1}/{pages})' if pages > 1 else ''
        dr.text((14, 14), f'{title}{ptxt} — Total {len(items)} items', fill=(240, 245, 255))
        for idx, (lbl, src) in enumerate(chunk):
            r, c = divmod(idx, cols)
            x0, y0 = c * cell_w, r * cell_h + 48
            dr.rectangle([x0 + 3, y0 + 3, x0 + cell_w - 3, y0 + cell_h - 3], outline=(60, 70, 92), width=2)
            try:
                im = src if isinstance(src, Image.Image) else Image.open(src)
                im = im.convert('RGBA')
                sc = min((cell_w - 18) / max(1, im.width), (cell_h - 40) / max(1, im.height))
                nw, nh = max(1, int(im.width * sc)), max(1, int(im.height * sc))
                im_r = im.resize((nw, nh), Image.Resampling.LANCZOS)
                bg = Image.new('RGBA', (nw, nh), (38, 44, 58, 255))
                bg.paste(im_r, (0, 0), im_r)
                sheet.paste(bg.convert('RGB'), (x0 + (cell_w - nw) // 2, y0 + 6 + (cell_h - 34 - nh) // 2))
            except Exception:
                pass
            dr.text((x0 + 8, y0 + cell_h - 22), str(lbl)[:28], fill=(215, 225, 240))
        suffix = f'_p{pi + 1}' if pages > 1 else ''
        op = f'{out_prefix}{suffix}.png'
        ensure_dir(os.path.dirname(op))
        sheet.save(op, optimize=True)
        out_paths.append(op)
        print(f'[sheet] Saved {op} ({len(chunk)} items)', flush=True)
    return out_paths


def main():
    packs_dir = 'packs_1_to_4'
    out_dir = 'docs/detailed_previews'
    ensure_dir(packs_dir)
    ensure_dir(out_dir)

    for zname in ['01_Map_Terrain_And_Ground.zip', '02_Trees_Rocks_And_Mountains.zip', '03_Skyboxes_And_Weather.zip', '04_Controls_And_HUD_Buttons.zip']:
        zp = os.path.join('dl_zips', zname)
        if os.path.exists(zp):
            print(f'[unzip] {zname} ...', flush=True)
            with zipfile.ZipFile(zp, 'r') as z:
                z.extractall(packs_dir)

    # 1. Pack 01: Assembled 3D+TopDown Map Renders
    p1 = os.path.join(packs_dir, '01_Map_Terrain_And_Ground')
    terr_root = os.path.join(p1, 'terrains')
    ground_dir = os.path.join(p1, 'ground_textures')
    map_cards = []
    if os.path.isdir(terr_root):
        for tname in sorted(os.listdir(terr_root)):
            td = os.path.join(terr_root, tname)
            if os.path.isdir(td) and tname != 'New Terrain':
                card = render_assembled_terrain_pair(td, ground_dir)
                if card is not None:
                    map_cards.append(card)
    if map_cards:
        cols = 2
        rows = (len(map_cards) + 1) // 2
        msheet = Image.new('RGB', (cols * 810, rows * 420 + 50), (18, 22, 30))
        dr = ImageDraw.Draw(msheet)
        dr.text((16, 14), f'PACK 01 — Assembled Terrains (Top-Down Splat+Trees & 3D View) — {len(map_cards)} Maps', fill=(245, 250, 255))
        for idx, card in enumerate(map_cards):
            r, c = divmod(idx, 2)
            msheet.paste(card, (c * 810 + 5, r * 420 + 50))
        msheet.save(os.path.join(out_dir, 'pack1_assembled_maps.png'), optimize=True)
        print('[sheet] Saved pack1_assembled_maps.png', flush=True)

    # 1b. Pack 01: ALL Ground & Grass Textures
    g_items = []
    for sub in ['ground_textures', 'grass_and_foliage']:
        sd = os.path.join(p1, sub)
        if os.path.isdir(sd):
            for fn in sorted(os.listdir(sd)):
                if fn.endswith('.png'):
                    g_items.append((fn[:-4], os.path.join(sd, fn)))
    make_grid_sheets(g_items, os.path.join(out_dir, 'pack1_ground_and_grass_ALL'), 'PACK 01 — All Ground, Splat & Grass Textures', cols=6, cell_w=240, cell_h=200, max_per_sheet=60)

    # 2. Pack 02: Render ALL 3D Distant Mountains, Trees, and Rocks (.glb)
    p2 = os.path.join(packs_dir, '02_Trees_Rocks_And_Mountains')
    mtn_items = []
    tree_rock_items = []
    for cat, target in [('distant_mountains', mtn_items), ('trees', tree_rock_items), ('rocks', tree_rock_items)]:
        m3d = os.path.join(p2, cat, 'models_3d')
        obj_fb = os.path.join(m3d, 'obj_files')
        if os.path.isdir(m3d):
            for fn in sorted(os.listdir(m3d)):
                if fn.endswith('.glb'):
                    im = render_mesh_thumbnail(os.path.join(m3d, fn), tex_fallback_dir=obj_fb, width=320, height=240)
                    target.append((f'[{cat[:4]}] {fn[:-4]}', im))
        sm = os.path.join(p2, cat, 'standalone_meshes')
        if os.path.isdir(sm):
            for fn in sorted(os.listdir(sm)):
                if fn.endswith('.glb') and not fn.endswith(('_LOD1.glb', '_LOD2.glb')):
                    im = render_mesh_thumbnail(os.path.join(sm, fn), width=320, height=240)
                    target.append((f'[mesh] {fn[:-4]}', im))
    make_grid_sheets(mtn_items, os.path.join(out_dir, 'pack2_distant_mountains_3d'), 'PACK 02 — Distant Mountains & Canyon Walls (3D Render)', cols=4, cell_w=340, cell_h=270, max_per_sheet=32)
    make_grid_sheets(tree_rock_items, os.path.join(out_dir, 'pack2_trees_and_rocks_3d'), 'PACK 02 — All 3D Trees & Rocks (3D Render)', cols=5, cell_w=300, cell_h=240, max_per_sheet=45)

    # 3. Pack 03: ALL Skyboxes & Weather VFX
    p3 = os.path.join(packs_dir, '03_Skyboxes_And_Weather')
    sky_items = []
    for sub in ['skyboxes_panorama_godot', 'weather_vfx']:
        sd = os.path.join(p3, sub)
        if os.path.isdir(sd):
            for fn in sorted(os.listdir(sd)):
                if fn.endswith('.png'):
                    sky_items.append((fn[:-4], os.path.join(sd, fn)))
    make_grid_sheets(sky_items, os.path.join(out_dir, 'pack3_skyboxes_and_weather_ALL'), 'PACK 03 — All 17 Skyboxes & Weather VFX', cols=5, cell_w=320, cell_h=200, max_per_sheet=50)

    # 4. Pack 04: ALL Gameplay Controls & Menu UI Buttons
    p4 = os.path.join(packs_dir, '04_Controls_And_HUD_Buttons')
    ctrl_gp = []
    for sub in ['gameplay_controls', 'misc_ui_textures']:
        sd = os.path.join(p4, sub)
        if os.path.isdir(sd):
            for fn in sorted(os.listdir(sd)):
                if fn.endswith('.png'):
                    ctrl_gp.append((fn[:-4], os.path.join(sd, fn)))
    make_grid_sheets(ctrl_gp, os.path.join(out_dir, 'pack4_gameplay_controls_ALL'), 'PACK 04 — All Gameplay Controls & HUD Buttons', cols=7, cell_w=210, cell_h=180, max_per_sheet=70)

    menu_ui = []
    sd = os.path.join(p4, 'menu_ui_buttons')
    if os.path.isdir(sd):
        for fn in sorted(os.listdir(sd)):
            if fn.endswith('.png'):
                menu_ui.append((fn[:-4], os.path.join(sd, fn)))
    make_grid_sheets(menu_ui, os.path.join(out_dir, 'pack4_menu_ui_buttons_ALL'), 'PACK 04 — All Menu UI Buttons & Icons', cols=8, cell_w=190, cell_h=165, max_per_sheet=80)

    print('[DONE] All detailed preview sheets generated!', flush=True)


if __name__ == '__main__':
    main()
