# Godot 4 Setup Guide — Scope, Binoculars, Map, Skybox & Weather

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
