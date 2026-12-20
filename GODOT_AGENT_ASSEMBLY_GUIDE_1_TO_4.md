# Godot 4 Assembly Guide — Packs 01 to 04 Only (For Godot Agent)

This guide covers exact integration & assembly in **Godot 4.x** using **ONLY Packs 01, 02, 03, and 04** from `razpreetwander/DeerAssetsFactory` (`v1-godot-packs`).

---

## Folder Mapping Inside Godot Project (`res://assets/`)

Extract the 4 ZIPs cleanly into:
- `res://assets/01_map_terrain/`  <- `01_Map_Terrain_And_Ground.zip`
- `res://assets/02_trees_rocks_mountains/` <- `02_Trees_Rocks_And_Mountains.zip`
- `res://assets/03_skybox_weather/` <- `03_Skyboxes_And_Weather.zip`
- `res://assets/04_controls_hud/` <- `04_Controls_And_HUD_Buttons.zip`

---

## Target Godot Main Scene Tree (`MainWorld.tscn`)

Build the scene with this exact clean node structure:

```text
MainWorld (Node3D)
├── WorldEnvironment (WorldEnvironment)        # Pack 03: Panorama Skybox + Distance Fog
├── SunLight (DirectionalLight3D)              # Shadows + Sky/Sun tint
├── TerrainGroup (Node3D)                      # Pack 01: Playable Map + Splat Ground
│   ├── PlayableTerrain (MeshInstance3D / Terrain3D)
│   └── BackgroundTerrain (MeshInstance3D)
├── DistantMountainsRing (Node3D)              # Pack 02: BackgroundMountains* around border
├── EnvironmentProps (Node3D)                  # Pack 02: Scattered Trees, Rocks, Grass MultiMesh
│   ├── TreesMultiMesh / TreeNodes
│   ├── RocksContainer
│   └── GrassMultiMesh (MultiMeshInstance3D)
├── Player (CharacterBody3D)                   # FPS / 3D Controller
│   ├── Camera3D (Camera3D)
│   └── WeatherRig (Node3D)                    # Pack 03: Follows PlayerXZ (Rain / Snow / Fog)
│       ├── RainParticles (GPUParticles3D)
│       ├── SnowParticles (GPUParticles3D)
│       └── AmbientAudio (AudioStreamPlayer)
└── HUDLayer (CanvasLayer)                     # Pack 04: Touch Joystick, Buttons & Sound
    ├── VirtualJoystick (Control)
    ├── ActionButtons (Control)                # Aim, Jump, Crouch, Run, Reload, etc.
    └── UIAudio (AudioStreamPlayer)
```

---

## Step 1: Assemble Pack 01 (`01_Map_Terrain_And_Ground`)

### Exact Files Provided
- `terrains/<Name>/`:
  - `<Name>_heightmap_16bit.png` (16-bit grayscale heightmap, north-up)
  - `<Name>_heightmap.r16` (raw little-endian uint16)
  - `<Name>_mesh.glb` (pre-built 3D terrain mesh already scaled to meters!)
  - `<Name>_splatmap_0.png` (RGBA blend mask for ground layers)
  - `<Name>_terrain_info.json` (`resolution`, `world_size_meters: [sx, sy, sz]`, `terrain_layers`, `tree_prototypes`)
  - `<Name>_trees.json` (`prototypes: [...]`, `instances: [{p, pos:[nx,ny,nz], rot, ws, hs}]`)
- `ground_textures/`: `*_albedo_*.png`, `*_normal_*.png`, `*_layer.json` (`tileSize: [x, y]`)
- `grass_and_foliage/`: `Grass01a_AlbedoTransparency.png`, `Grass01c_AlbedoTransparency.png`, `GrassFrond01AlbedoAlpha 1.png`, `GrassWide.png`, etc.

### How to Set Up Terrain in Godot 4
1. **Option A — Fast Direct Drop-in (Recommended to start immediately):**
   - Instance `GeneratorTerrain_mesh.glb` (or `AlaskaTerrain_mesh.glb` / `ArizonaTerrain_mesh.glb` / `ColoradoTerrain_mesh.glb`) into `TerrainGroup`.
   - Generate collision: Select mesh in Editor -> **Mesh -> Create Trimesh Static Body** (or via code `mesh_instance.create_trimesh_collision()`).
   - Also place `BackgroundTerrain_mesh.glb` outside playable bounds as outer rolling hills.
2. **Option B — Using `Terrain3D` / `HTerrain` Plugin:**
   - Import `<Name>_heightmap_16bit.png` (set height scale = `world_size_meters[1]`, horizontal size = `world_size_meters[0]`).
   - Import `<Name>_splatmap_0.png` to drive RGBA texture splatting.
3. **Splatmap Ground Shader (`StandardMaterial3D` or `ShaderMaterial`):**
   - Assign 4 layers from `ground_textures/` matching `terrain_layers` in `<Name>_terrain_info.json` (e.g., Grass R, Soil G, Mud B, Rock/Snow A), tiling by `world_size / tileSize` (~`30.0` to `80.0`), plus their `_normal` maps!
   - Sample `splatmap_0.png` across UV `(0..1)`:
     ```glsl
     shader_type spatial;
     uniform sampler2D splatmap;
     uniform sampler2D tex_r : source_color;
     uniform sampler2D tex_g : source_color;
     uniform sampler2D tex_b : source_color;
     uniform sampler2D tex_a : source_color;
     uniform float uv_scale = 45.0;

     void fragment() {
         vec4 w = texture(splatmap, UV);
         vec2 tuv = UV * uv_scale;
         vec3 col = texture(tex_r, tuv).rgb * w.r
                  + texture(tex_g, tuv).rgb * w.g
                  + texture(tex_b, tuv).rgb * w.b
                  + texture(tex_a, tuv).rgb * w.a;
         float sum_w = max(0.001, w.r + w.g + w.b + w.a);
         ALBEDO = col / sum_w;
     }
     ```
4. **Grass Cards (`MultiMeshInstance3D`):**
   - Create a crossed-quad mesh (`PlaneMesh` or 2 intersecting `QuadMesh`es) with `GrassFrond01AlbedoAlpha 1.png` / `Grass01a_AlbedoTransparency.png` (`Transparency = Alpha Scissor`, `Alpha Scissor Threshold = 0.45`, `Cull Mode = Disabled`).
   - Scatter 2,000–8,000 grass instances near player or across terrain height raycasts.

---

## Step 2: Assemble Pack 02 (`02_Trees_Rocks_And_Mountains`)

### Exact Folders Provided
- `distant_mountains/models_3d/*.glb` (e.g. `BackgroundMountainsGrassy.glb`, `BackgroundMountainsSnowy.glb`, `BackgroundMountainsDesert0..2.glb`, `WallTree_MountainBiome_Layer0..2.glb`) + `obj_files/` + `textures/`
- `trees/models_3d/*.glb` (`BigPine.glb`, `BiggerPine.glb`, `BiggerPine_Snowy.glb`, `ForestPine.glb`, `Spruce.glb`, `OakBigger.glb`, `Beech.glb`, `Sycamore.glb`, `Juniper.glb`, `Cactus.glb`, `DesertTree.glb`)
- `rocks/models_3d/*.glb` (`MountainRock0_Grey.glb` .. `MountainRock13_Red.glb`, `Rock0_desert.glb`, etc.)

### Assembly Rules
1. **Distant Mountains Ring (`door wale pahad`):**
   - Place `BackgroundMountains*.glb` and `WallTree_MountainBiome_Layer*.glb` just beyond the playable terrain edges (`pos >= world_size`) facing inward.
   - Disable cast shadows on distant mountain meshes (`cast_shadow = SHADOW_CASTING_SETTING_OFF`) for mobile FPS performance!
2. **Exact Tree Placement from `*_trees.json`:**
   - Notice Unity `TreeInstance.position` `[nx, ny, nz]` in `*_trees.json` is normalized (`0.0 .. 1.0`)!
   - Use this GDScript helper to spawn all original trees onto the terrain at their exact coordinates:
     ```gdscript
     func spawn_trees_from_json(json_path: String, info_path: String, tree_scenes: Array[PackedScene], parent: Node3D) -> void:
         var info = JSON.parse_string(FileAccess.get_file_as_string(info_path))
         var data = JSON.parse_string(FileAccess.get_file_as_string(json_path))
         var sz: Array = info["world_size_meters"] # [sx, sy, sz]
         for inst in data["instances"]:
             var proto_idx: int = int(inst["p"]) % tree_scenes.size()
             var node := tree_scenes[proto_idx].instantiate() as Node3D
             var p: Array = inst["pos"]
             node.position = Vector3(p[0] * sz[0], p[1] * sz[1], p[2] * sz[2])
             node.rotation.y = inst["rot"]
             node.scale = Vector3(inst["ws"], inst["hs"], inst["ws"])
             parent.add_child(node)
     ```
   - *(Tip for mobile/high FPS: convert identical `tree_prototypes` to `MultiMeshInstance3D` instead of 2,000 separate nodes!)*
3. **Tree Material Check:** Ensure leaf materials in `.glb` have **Alpha Scissor** (`0.4`–`0.5`) and **Cull Mode = Disabled** so foliage renders crisp from both sides.

---

## Step 3: Assemble Pack 03 (`03_Skyboxes_And_Weather`)

### Exact Folders Provided
- `skyboxes_panorama_godot/*_panorama.png` (`2048x1024` seamless Equirectangular panoramas — 17 skies including `Day Sun Peak Summersky`, `Epic Sunset B Equirect`, `Pink Sunset 2`, `Haze_ColdIncomingSnow_EquiRect`, `AlaskaBiomeCubemap`, `DesertBiomeCubemap`, `MountainsCubemap`, `RainyForestCubemap`, `cloud_layers_16k`, etc.)
- `cubemap_6faces/<Name>/` (`posX_right.png` .. `negZ_back.png`)
- `weather_vfx/`: `DAX_Rain_0.png`, `RainEmitCircle.png`, `SnowParticle.png`, `GroundFogPuff.png`, `CloudsMask.png`, `T_particle_cloud_01_M.png`, `wind_compass.png`, `wind_arrow.png`
- `weather_audio/`: `RainAmbience.wav`, `SnowAmbience.wav`, `WinterAmbience.wav`, `DesertAmbience.wav`, `ForestAmbince.wav`, `Gaia Ambient Audio Night.wav`

### Assembly Rules
1. **Skybox (`Aasman`) Setup:**
   - Select `WorldEnvironment` -> Create new `Environment`:
     - `Background -> Mode = Sky`
     - Create `Sky` -> `Sky Material = PanoramaSkyMaterial`
     - Assign any `*_panorama.png` to `Panorama`.
     - Enable `Tonemap -> Mode = ACES` or `Filmic` (`Exposure = 1.0`).
     - Enable `Fog` or `VolumetricFog` matched to sky horizon color (`fog_density = 0.0015 .. 0.004`) so **Distant Mountains blend seamlessly into the sky!**
2. **Weather Toggle System (Clear / Rain / Snow / Fog):**
   - Attach `WeatherRig` as a child of Player or update its `global_position = player.global_position + Vector3(0, 12, 0)` every frame.
   - **Rain (`GPUParticles3D`)**:
     - `Amount = 800–1500`, `Lifetime = 0.9`, Box Emission `(30, 2, 30)`, `Gravity = (0, -25, 0)`.
     - Pass `QuadMesh` with `StandardMaterial3D`: `Albedo Texture = DAX_Rain_0.png`, `Transparency = Alpha`, `Billboard = Particle Billboard` (or Y-stretched).
     - Play `RainAmbience.wav` looped (`AudioStreamPlayer`).
   - **Snow (`GPUParticles3D`)**:
     - `Amount = 600–1000`, `Lifetime = 4.0`, Box Emission `(35, 2, 35)`, `Gravity = (0, -1.8, 0)`, gentle Turbulence / Wind X-Z velocity.
     - Texture = `SnowParticle.png` (`Billboard = Enabled`, `Transparency = Alpha`).
     - Play `SnowAmbience.wav` or `WinterAmbience.wav`.
   - **Ground Fog (`GPUParticles3D`)**:
     - Low wide box emission near ground `(40, 1, 40)`, slow drift, Texture = `GroundFogPuff.png` with soft alpha `0.15–0.25`.
   - **Wind UI**: Rotate `wind_arrow.png` inside `wind_compass.png` (`rotation = wind_angle - camera_yaw`).

---

## Step 4: Assemble Pack 04 (`04_Controls_And_HUD_Buttons`)

### Exact Folders Provided
- `gameplay_controls/`: 107 transparent PNGs:
  - Movement/Look: `Atlas_JoystickHandle.png`, `Atlas_Touch.png`, `Atlas_Run.png`, `Atlas_Jump.png`, `Atlas_Crouch.png`
  - Combat/Action: `Atlas_Aim.png`, `Atlas_Bullet.png`, `Atlas_Reload.png`, `Atlas_Hand.png`, `Atlas_Binoculars.png`, `Atlas_HawkEye.png`
  - Compass/HUD: `CompassSpinningWheelBg.png`, `CompassSpinningWheelSideArrow.png`, `CompassSpinningWheelSideElement.png`, `Atlas_ButtonRound1..5.png`, `Atlas_Bar.png`, `Btn_Close1.png`
  - Vehicle buttons (optional): `Atlas_Drive.png`, `Atlas_Gas.png`, `Atlas_Brake.png`, `Atlas_LeftArrow.png`, `Atlas_TurnArrow.png`
- `menu_ui_buttons/`: 221 UI icons & buttons (`Joystick.png`, `JoystickBG.png`, `Button2.png`, `Button3.png`, `ButtonRound*.png`, `SliderHandle*.png`, `SettingsIcon.png`)
- `ui_audio/`: Footsteps (`Footsteps_*`), `Ui Success*`, `Error 4`, `ShortBeep`, `Swoosh1/2`

### Assembly Rules (Responsive Mobile HUD)
1. **CanvasLayer Anchors & Safe Area:**
   - Set Project Settings -> **Display -> Window -> Stretch Mode = `canvas_items`**, Aspect = `expand` (Landscape).
   - Place controls inside a `MarginContainer` / `Control` anchored full-rect with safe padding (`24px`).
2. **Left Side — Virtual Joystick (`VirtualJoystick.gd`):**
   - Outer ring `TextureRect`: `JoystickBG.png` (Bottom-Left anchor, ~`180x180 dp`, `modulate.a = 0.65`).
   - Inner knob `TextureRect`: `Atlas_JoystickHandle.png` (centered, clamped to `radius = 65px`).
   - On `InputEventScreenTouch` / `InputEventScreenDrag` inside left half of screen -> compute normalized `move_vec = offset / max_radius` -> feed into `Player` movement (`Input` or direct `move_vec`).
3. **Right Side — Look Swipe + Action Buttons:**
   - Any `InputEventScreenDrag` on empty right-half screen area rotates camera Yaw (`Player.rotate_y`) and Pitch (`Camera3D.rotate_x`, clamped `-80° .. +80°`).
   - Place `TouchScreenButton` (or `TextureButton` with pressed scale tween `0.92`):
     - **Fire**: `Atlas_ButtonRound1.png` background + `Atlas_Bullet.png` icon
     - **Aim / Zoom**: `Atlas_ButtonRound4.png` + `Atlas_Aim.png`
     - **Crouch / Prone**: `Atlas_Crouch.png`
     - **Jump**: `Atlas_Jump.png`
     - **Sprint / Run**: `Atlas_Run.png`
     - **Reload**: `Atlas_Reload.png`
4. **Top Center — Compass Strip:**
   - Use `CompassSpinningWheelBg.png` + `CompassSpinningWheelSideArrow.png`; shift/scroll marker or UVs cleanly from `player.rotation.y` (`0..360°`).
5. **Footsteps & UI Feedback:**
   - Connect `AudioStreamPlayer` to play `Footsteps_DirtyGround_Run_*.wav` on ground step intervals while moving on terrain, and `ShortBeep.wav` / `Swoosh1.wav` on HUD button clicks.

---

## Quick Verification Checklist for Godot Agent
- [ ] Playable terrain (`GeneratorTerrain_mesh.glb` or `Terrain3D`) + `BackgroundTerrain` have collision and ground splat shader.
- [ ] Distant Mountains ring surrounds map edges and blends smoothly with `WorldEnvironment` Fog.
- [ ] `*_trees.json` instances spawn on terrain with `Alpha Scissor` leaf materials.
- [ ] `PanoramaSkyMaterial` uses `*_panorama.png` skybox + Rain/Snow/Fog `GPUParticles3D` toggle works.
- [ ] Virtual Joystick + Right-half camera look + Touch action buttons work cleanly with multi-touch (`InputEventScreenTouch` index tracking!).
