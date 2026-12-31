"""The built-in MCP tool catalog and execution metadata."""

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Literal

from .core import concurrency as locks
from .core.contracts import (
    CONTACT_SHEET_FILE_PATHS,
    CONTACT_SHEET_SIZE,
    CONTACT_SHEET_SOURCE,
    GIF_FRAME_SELECTION,
    OFFSET_LAYER_SELECTION,
    REVIEW_BASELINE,
    REVIEW_BATCH_BASELINE,
    REVIEW_LAYER_SELECTION,
    STATIC_BLOCK_SELECTION, STATIC_NAMES, STATIC_SELECTION,
    TEXTURE_FRAME_SELECTION,
    ExclusiveArguments,
)
from .core.pixel_metrics import REVIEW_QUALITY_CHECKS


class Stage(Enum):
    INIT = (1, "Step 1: Init")
    DRAW = (2, "Step 2: Draw")
    EDIT = (2, "Step 2: Edit")
    INSPECT = (3, "Step 3: Inspect")
    REVIEW = (3, "Step 3: Review")
    EXPORT = (4, "Step 4: Export")
    UTILITY = (0, "Utility")
    ESCAPE_HATCH = (2, "Escape Hatch")

    def __init__(self, step: int, label: str):
        self.step = step
        self.label = label


type Effect = Literal["read", "conditional_write", "edit_project", "write_artifact", "session", "escape_hatch"]
type ToolTier = Literal["core", "extension"]
type ToolInvocation = Literal["direct", "call_tool"]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    module: str
    category: str
    name: str
    tier: ToolTier
    stage: Stage
    effect: Effect
    intent_group: str
    terms: tuple[str, ...]
    examples: tuple[dict, ...]
    effect_note: str | None = None
    distinction: str | None = None
    resources: locks.LockPlanner | None = locks.lock_write
    exclusive_arguments: tuple[ExclusiveArguments, ...] = ()
    unknown_argument_hints: tuple[tuple[str, str], ...] = ()

    @property
    def invocation(self) -> ToolInvocation:
        return "direct" if self.tier == "core" else "call_tool"


_ITEM_TERMS = ("物品贴图", "物品图标", "item texture", "item icon")
_ITEM_REVIEW = {
    "frame_index": 1, "backgrounds": ["mc_slot_frame", "mc_hud"],
    "thumbnail_sizes": ["native"], "grid_mode": "none",
}
_PNG_COMPARISON_TERMS = ("PNG 与工程一致性", "工程像素", "compare PNG", "PNG matches project")
_PREFLIGHT_TERMS = (*_PNG_COMPARISON_TERMS, "导出预检", "目标未变化", "export preflight", "dry run")
_PREFLIGHT_GUIDANCE = (
    "dry_run=true reports changes[].status (created, modified, unchanged or conflict) without publishing. "
    "For pixel locations use get_sprite_map or review_frame."
)
_BLOCK_TERMS = ("minecraft block", "minecraft 方块", "方块贴图")
_PREVIEW_3D_TERMS = ("3d preview", "3D预览", "立体预览")
_PLANT_TERMS = ("minecraft 植株", "minecraft 植物", "minecraft 作物", "minecraft plant", "cross model", "crop model")
_MODEL_TERMS = (
    "非完整方块", "不完整方块", "半透明方块", "透明方块", "玻璃", "玻璃板", "台阶", "楼梯", "自动UV", "UV映射",
    "minecraft model", "non-full block", "glass", "translucent", "cutout", "slab", "stairs", "auto uv", "cullface",
)
_MODEL_SHAPE = ExclusiveArguments(("preset", "elements"), "Choose either preset or elements")
_REVIEW_MODEL_SHAPE = ExclusiveArguments(
    ("preset", "elements", "model_path"), "Choose at most one of preset, elements, or model_path",
)
_MODEL_TEXTURE_SIZE_HINTS: tuple[tuple[str, str], ...] = (
    (
        "texture_size",
        "Hint: texture_size is only used by create_minecraft_model/update_minecraft_model for new blank slots; "
        "review and export always read actual dimensions from project slices or PNGs.",
    ),
)

_TOOLS = (
    # canvas
    ToolSpec(
        "canvas", "minecraft", "create_minecraft_block", "extension", Stage.INIT,
        effect="edit_project", intent_group="minecraft_block", resources=locks.lock_create,
        distinction="Initialize a one-frame Java full cube project with named slot slices and groups.",
        terms=(*_BLOCK_TERMS, "创建方块", "方块展开图", "六面贴图", "创建 Minecraft 方块", "create minecraft block", "cube net", "cube template"),
        examples=({"filename": "machine.aseprite", "template": "orientable_with_bottom"},),
    ),
    ToolSpec(
        "canvas", "minecraft", "create_minecraft_model", "extension", Stage.INIT,
        effect="edit_project", intent_group="minecraft_model", resources=None,
        exclusive_arguments=(_REVIEW_MODEL_SHAPE,),
        distinction="Initialize a layered static Java model project with embedded model spec, slices and optional UV guide.",
        terms=(*_MODEL_TERMS, "创建模型", "初始化模型", "创建静态模型", "创建方块模型", "模型贴图工程", "UV引导",
               "create minecraft model", "init model project", "model uv project", "model canvas"),
        examples=(
            {"filename": "window.aseprite", "preset": "framed_glass"},
            {"filename": "pot.aseprite", "model_path": "D:/mod/src/main/resources/assets/example/models/block/pot.json"},
        ),
    ),
    ToolSpec(
        "canvas", "canvas", "create_canvas", "core", Stage.INIT,
        effect="edit_project", intent_group="canvas",
        resources=locks.lock_create,
        distinction=("Start semantic layers or nested groups. Use separate draw_sprite_maps grids to retain covered "
                     "pixels and review the first color planes inline."),
        terms=(
            "建布", "新建画布", "创建画布", "新建工程", "初始化图层", "嵌套图层", "套装", "create canvas", "new project",
            "分层绘制", "分层创建", "语义分层", "遮挡像素", "layered sprite", "semantic layers", "covered pixels", "layer groups",
        ),
        examples=(
            {
                "width": 16, "height": 16, "filename": "D:/art/coin.aseprite",
                "initial_layers": ["base", "shine"],
            },
            {
                "width": 16, "height": 16, "filename": "D:/art/potion.aseprite",
                "initial_layers": ["bottle_back", "potion_liquid", "bottle_front"],
                "palette": ["#1E1428", "#6DC2CA", "#DEEED6"],
            },
            {
                "width": 16, "height": 64, "filename": "D:/art/cat_armor_set.aseprite",
                "layer_groups": [
                    {"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]},
                    {"name": "chestplate", "layers": ["base", "shade", "highlight", "accents", "outline"]},
                ],
            },
        ),
    ),
    ToolSpec(
        "canvas", "canvas", "create_atlas_project", "extension", Stage.INIT,
        effect="edit_project", intent_group="canvas",
        resources=locks.lock_atlas_create,
        distinction="Split a PNG into editable atlas regions.",
        terms=("PNG 图集迁移", "分区导入", "create atlas project", "import regions"),
        examples=({
            "filename": "D:/art/ui.aseprite", "image_path": "D:/art/ui.png",
            "regions": [{"source": {"x": 0, "y": 0, "width": 16, "height": 16},
                         "layer_path": ["icons", "base"], "slice": {"name": "icon"}}],
        },),
    ),
    ToolSpec(
        "canvas", "layers", "add_layer", "core", Stage.EDIT,
        effect="edit_project", intent_group="layer_creation",
        distinction="Create a drawable image layer.",
        terms=("添加图层", "新建图层", "增加图层", "add layer", "new layer"),
        examples=({"layer_name": "ink"},),
    ),
    ToolSpec(
        "canvas", "layers", "add_group", "core", Stage.EDIT,
        effect="edit_project", intent_group="layer_creation",
        distinction="Create a container for layers or groups.",
        terms=("添加分组", "新建分组", "图层组", "添加组", "新建组", "add group", "create layer group"),
        examples=({"group_name": "art"},),
    ),
    ToolSpec(
        "animation", "animation", "set_frame_durations", "extension", Stage.EDIT,
        effect="edit_project", intent_group="frame_timing",
        distinction="Set specific frames independently.",
        terms=("单帧时长", "帧时长", "批量设置帧时长", "动画定时", "frame duration", "batch frame durations"),
        examples=(
            {"frames": [{"frame_index": 8, "duration_ms": 150}]},
            {"frames": [{"frame_index": 1, "duration_ms": 240}, {"frame_index": 2, "duration_ms": 100}]},
        ),
    ),
    # drawing
    ToolSpec(
        "drawing", "drawing", "draw_pixels_at", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Set individual pixel colors.",
        terms=('画像素', 'draw pixels'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'pixels': [{'x': 0, 'y': 0, 'color': '#EFD48B'}]},
        ),
    ),
    ToolSpec(
        "drawing", "drawing", "draw_line_at", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Draw one straight line.",
        terms=('画线', 'line'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x1': 0, 'y1': 0, 'x2': 5, 'y2': 5},),
    ),
    ToolSpec(
        "drawing", "drawing", "draw_rectangle_at", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Draw a rectangle with an optional fill.",
        terms=('矩形', 'rectangle'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "drawing", "drawing", "fill_area_at", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Flood-fill from a seed pixel.",
        terms=('油漆桶', 'flood fill'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "drawing", "drawing", "apply_gradient_rect", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Fill a rectangle with a color gradient.",
        terms=('渐变填充', 'linear gradient'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'color_start': '#2E1945', 'color_end': '#ECC38B'},
        ),
    ),
    ToolSpec(
        "drawing", "drawing", "draw_ellipse_at", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Draw an ellipse by center and radii.",
        terms=("画圆", "圆形", "椭圆", "circle", "ellipse"),
        examples=(
            {"layer_name": "ink", "frame_index": 1, "center_x": 4, "center_y": 4, "radius_x": 3, "radius_y": 3},
            {'layer_name': 'ink', 'frame_index': 1, 'center_x': 4, 'center_y': 4, 'radius_x': 4, 'radius_y': 3},
        ),
    ),
    # export
    ToolSpec(
        "export", "export", "export_sprite", "core", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Write the entire timeline as GIF or numbered images.",
        resources=None,
        terms=("导出精灵", "导出动画", "整个工程", "全部帧", "export sprite", "animated gif", "png sequence"),
        examples=({"output_filename": "animation.gif", "format": "gif"},),
    ),
    ToolSpec(
        "export", "export", "copy_sprite", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="export",
        distinction="Copy the entire .aseprite project verbatim (preserves all layers, frames, tags, and slices).",
        resources=None,
        terms=('复制工程', 'copy sprite'),
        examples=({'output_filename': 'copy.aseprite'},),
    ),
    ToolSpec(
        "export", "export", "export_slice_project", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="export",
        distinction="Extract a named slice and layer group into a standalone layered .aseprite project (preserves slice frame and transparent padding).",
        resources=None,
        terms=(
            "按切片导出工程", "切片导出工程", "拆出分层工程", "提取切片工程", "export slice project",
            "export layered slice", "slice to aseprite", "extract slice",
        ),
        examples=({
            "slice_name": "b_purrmint_sprig",
            "layer_group": ["b_purrmint"],
            "output_filename": "D:/art/purrmint_sprig.aseprite",
        },),
    ),
    ToolSpec(
        "export", "export", "export_frame", "core", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Write an approved frame directly. For a dry run use export_minecraft_texture or export_static_textures.",
        resources=None,
        terms=(
            "导出帧", "导出单帧", "单帧", "导出图片", "导出PNG", "PNG预览", "export frame", "single frame", "still image",
            "png preview",
        ),
        examples=({"frame_index": 1, "output_filename": "D:/art/icon.png"},
                  {"frame_index": 1, "output_filename": "D:/art/mod_icon_256.png", "scale": 4}),
    ),
    ToolSpec(
        "export", "export", "export_tag", "core", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Write one animation tag as GIF or PNGs.",
        resources=None,
        terms=("导出标签", "标签动画", "export tag", "tagged gif"),
        examples=({"tag_name": "walk", "output_filename": "walk.gif"},),
    ),
    ToolSpec(
        "export", "minecraft", "export_minecraft_texture", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Write one texture or a looping animated strip with Minecraft tick timing. " + _PREFLIGHT_GUIDANCE,
        resources=None,
        exclusive_arguments=(TEXTURE_FRAME_SELECTION,),
        terms=(*_PREFLIGHT_TERMS, "纹理导出", "导出纹理", "动画贴图", "资源包", "mcmeta", "minecraft texture", "animated texture"),
        examples=(
            {"output_filename": "D:/art/coin.png", "frame_index": 1, "dry_run": True},
            {"output_filename": "D:/art/coin.png", "emit_mcmeta": "always"},
            {"output_filename": "D:/art/texture.png", "tag_name": "loop"},
        ),
    ),
    ToolSpec(
        "export", "minecraft", "export_minecraft_model", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="minecraft_model", resources=None,
        exclusive_arguments=(_MODEL_SHAPE,),
        unknown_argument_hints=_MODEL_TEXTURE_SIZE_HINTS,
        distinction="Export non-full boxes or glass with UVs, PNGs, blockstates (honoring front_facing) and loader hints.",
        terms=(*_MODEL_TERMS, "导出非完整方块", "导出玻璃", "导出半透明方块", "导出模型", "export minecraft model",
               "export glass", "force_translucent", "front_facing", "neoforge", "fabric"),
        examples=({"block_id": "example:glass", "output_directory": "resources", "dry_run": True},),
    ),
    ToolSpec(
        "export", "minecraft", "export_minecraft_block", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="minecraft_block", resources=None,
        distinction="Generate a full cube model with six face bindings, default blockstate and PNGs under the mod root.",
        terms=(*_BLOCK_TERMS, "导出 Minecraft 方块", "导出方块", "方块资源", "方块模型", "方块六面绑定", "方块状态", "export minecraft block",
               "export block model", "cube blockstates", "block face textures"),
        examples=({"template": "cube_all", "block_id": "example:stone", "output_directory": "resources", "dry_run": True},),
    ),
    ToolSpec(
        "export", "export", "export_static_textures", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="static_textures", resources=None,
        distinction="Write separate PNGs from frames, slices or block slots. Preserve JSON and sidecars. " + _PREFLIGHT_GUIDANCE,
        exclusive_arguments=(STATIC_NAMES, STATIC_SELECTION, *STATIC_BLOCK_SELECTION),
        terms=(*_PREFLIGHT_TERMS, "更新贴图", "仅更新贴图", "更新槽位", "更新单个槽位", "导出切片", "切片导出", "export slices",
               "纯贴图", "批量静态贴图", "仅更新 PNG", "导出生长帧", "按帧导出", "static textures", "textures only",
               "export frames as png", "export static textures", "batch png", "growth stage png"),
        examples=({"tag_name": "growth", "output_directory": "textures/block", "dry_run": True,
                   "filename_pattern": "mint_stage_{stage_index}.png"},),
    ),
    ToolSpec(
        "export", "minecraft", "export_minecraft_plant", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="minecraft_plant",
        distinction="Write plant or crop growth stages as separate PNGs with models and blockstates.",
        resources=None,
        exclusive_arguments=(TEXTURE_FRAME_SELECTION,),
        terms=(
            "导出植株", "导出植物", "导出作物", "生长阶段导出", "植株导出", "作物导出", "作物模型", "方块状态",
            *_PLANT_TERMS, "export minecraft plant",
            "export plant", "export crop", "growth stage export", "crop blockstates", "plant block model",
        ),
        examples=(
            {
                "filename": "D:/art/tomato.aseprite",
                "model_template": "crop",
                "block_id": "example:crops/tomato",
                "output_directory": "D:/mod/src/main/resources",
            },
            {
                "filename": "D:/art/tomato.aseprite",
                "model_template": "crop",
                "block_id": "example:tomato",
                "output_directory": "D:/mod/src/main/resources",
                "tag_name": "growth",
                "age_ranges": [[0, 1], [2, 3], [4, 6], [7, 7]],
                "minecraft_version": "1.21.1",
            },
        ),
    ),
    ToolSpec(
        "export", "layers", "import_image_as_layer", "core", Stage.EDIT,
        effect="edit_project", intent_group="export",
        resources=locks.lock_image_import,
        distinction="Place an external raster on a project layer.",
        terms=("导入图片", "导入参考图", "导入图层", "import png", "import image"),
        examples=({"image_path": "reference.png", "layer_name": "guide", "frame_index": 1},),
    ),
    # animation
    ToolSpec(
        "animation", "animation", "add_frames", "core", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Append frames to the timeline.",
        terms=("增帧", "新增帧", "添加帧", "添加一帧", "加帧", "add frame", "new frame", "append frames"),
        examples=({"count": 1}, {"count": 3, "duration_ms": 100}),
    ),
    ToolSpec(
        "animation", "animation", "set_frame_duration_all", "core", Stage.EDIT,
        effect="edit_project", intent_group="frame_timing",
        distinction="Apply one duration to the entire timeline.",
        terms=("全部帧时长", "统一帧时长", "所有帧", "all frames", "uniform timing"),
        examples=({"duration_ms": 100},),
    ),
    ToolSpec(
        "animation", "layers", "set_layer_visibility", "core", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Show or hide a project layer.",
        terms=("图层可见性", "显示图层", "隐藏图层", "hide layer", "show layer"),
        examples=({"layer_name": "ink", "visible": False},),
    ),
    ToolSpec(
        "animation", "layers", "set_layer_opacity", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Change opacity across all frames of a layer.",
        terms=('图层透明度', 'layer opacity'),
        examples=({'layer_name': 'ink', 'opacity': 128},),
    ),
    ToolSpec(
        "animation", "analysis", "get_sprite_info", "core", Stage.INSPECT,
        effect="read", intent_group="animation",
        resources=locks.lock_read,
        distinction="Inspect a project before patching. Use its exact layer path, frame and a small region in review_frame.",
        terms=(
            "工程信息", "图层树", "查看图层", "图层列表", "帧数", "工程结构", "sprite info", "layer tree", "list layers",
            "project metadata",
        ),
        examples=({},),
    ),
    ToolSpec(
        "animation", "animation", "duplicate_frame_range", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Repeat a range on the timeline.",
        terms=('复制帧范围', 'duplicate frames'),
        examples=({'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "animation", "set_cel_position", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Move one cel to an absolute position.",
        terms=('移动画格', 'cel position'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "animation", "animation", "create_cel", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Add a cel on one layer and frame.",
        terms=('新建画格', 'create cel'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "animation", "clear_cel", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Clear one cel.",
        terms=('清除画格', 'clear cel'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "animation", "copy_cel", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Copy one layer's cel to another frame.",
        terms=('复制画格', 'copy cel'),
        examples=({'layer_name': 'ink', 'source_frame': 1, 'target_frame': 2},),
    ),
    ToolSpec(
        "animation", "animation", "copy_frame", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Copy a frame across layers.",
        terms=('复制帧', 'copy frame'),
        examples=({'source_frame': 1},),
    ),
    ToolSpec(
        "animation", "animation", "propagate_frame_to_range", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Repeat a frame across a range.",
        terms=('传播帧', 'propagate frame'),
        examples=({'source_frame': 1, 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "animation", "set_tag", "core", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Name a frame range and set playback direction.",
        terms=("动画标签", "设置标签", "帧标签", "tag animation", "frame tag"),
        examples=({"name": "walk", "from_frame": 1, "to_frame": 4},),
    ),
    ToolSpec(
        "animation", "animation", "propagate_cels", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Repeat selected layers across frames.",
        terms=('传播画格', 'propagate cels'),
        examples=({'layer_names': ['ink'], 'source_frame': 1, 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "animation", "delete_frame", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Remove a timeline frame.",
        terms=('删除帧', 'delete frame'),
        examples=({'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "animation", "delete_tag", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Remove a tag and keep its frames.",
        terms=('删除标签', 'delete tag'),
        examples=({'name': 'loop'},),
    ),
    ToolSpec(
        "animation", "animation", "set_cel_opacity", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Change one cel's opacity.",
        terms=('画格透明度', 'cel opacity'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'opacity': 128},),
    ),
    # palette
    ToolSpec(
        "palette", "palette", "get_palette", "core", Stage.INSPECT,
        effect="read", intent_group="palette",
        distinction="Read stored palette slots.",
        resources=locks.lock_read,
        terms=("读取色板", "读取调色板", "已存色板", "stored palette", "read palette"),
        examples=({},),
    ),
    ToolSpec(
        "palette", "palette", "set_palette", "core", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Store an ordered set of colors.",
        terms=("设置色板", "保存色板", "调色板", "写入色板", "set palette", "store palette"),
        examples=({"colors": ["#112233", "#eeddaa"]},),
    ),
    ToolSpec(
        "palette", "palette", "remap_colors_in_cel_range", "extension", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Apply explicit color pairs across frames.",
        terms=("批量换色", "跨帧换色", "recolor"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'mappings': [{'from': '#123456', 'to': '#654321'}]},
        ),
    ),
    ToolSpec(
        "palette", "palette", "list_palette_presets", "extension", Stage.UTILITY,
        effect="read", intent_group="palette",
        resources=locks.lockless,
        distinction="Browse named color sets.",
        terms=('色板预设', 'palette presets'),
        examples=({},),
    ),
    ToolSpec(
        "palette", "palette", "apply_palette_preset", "extension", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Store a preset on the project.",
        terms=('应用色板', 'apply palette preset'),
        examples=({'preset': 'gameboy'},),
    ),
    ToolSpec(
        "palette", "palette", "generate_color_ramp", "core", Stage.UTILITY,
        effect="read", intent_group="palette",
        resources=locks.lockless,
        distinction="Derive colors from a base color.",
        terms=("色阶", "明暗过渡", "配色", "ramp", "shading"),
        examples=(
            {"base_color": "#6DC2CA", "steps": 5, "hue_shift_degrees": 20, "lightness_range": 0.5},
            {"base_color": "#F4E6D6", "steps": 5, "tone_mode": "cool_shadow", "preserve_endpoint_contrast": True},
        ),
    ),
    ToolSpec(
        "palette", "palette", "recolor_by_luminance", "extension", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Map colors by brightness rank.",
        terms=("亮度秩换色", "材质换色", "recolor by luminance", "palette swap"),
        examples=({"layer_name": ["body", "ink"], "target_palette": ["#17223B", "#6B99C2", "#E4EBF4"]},),
    ),
    ToolSpec(
        "palette", "palette", "quantize_to_palette", "extension", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Snap pixels to a palette.",
        terms=('色板量化', 'quantize palette'),
        examples=({},),
    ),
    ToolSpec(
        "palette", "palette", "set_color_mode", "extension", Stage.EDIT,
        effect="edit_project", intent_group="palette",
        distinction="Convert the project's color mode.",
        terms=('色彩模式', 'color mode'),
        examples=({'mode': 'rgb'},),
    ),
    # pixel_read
    ToolSpec(
        "pixel_read", "pixel_read", "get_pixel_color", "extension", Stage.INSPECT,
        effect="read", intent_group="pixels",
        distinction="One raw cel pixel.",
        resources=locks.lock_read,
        terms=("读取像素", "读取原始像素", "单点取色", "raw cel pixel", "pixel color"),
        examples=({'x': 0, 'y': 0, 'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "pixel_read", "pixel_read", "get_pixels_rect", "extension", Stage.INSPECT,
        effect="read", intent_group="pixels",
        distinction="A rectangle of raw cel pixels.",
        resources=locks.lock_read,
        terms=("读取像素区域", "原始像素区域", "矩形区域", "raw cel rectangle", "pixel region"),
        examples=({'region': {'width': 8, 'height': 8}, 'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "pixel_read", "pixel_read", "get_composite_pixel", "extension", Stage.INSPECT,
        effect="read", intent_group="pixels",
        distinction="One pixel after compositing visible layers.",
        resources=locks.lock_read,
        terms=("读取合成像素", "可见合成取色", "composite pixel", "visible pixel"),
        examples=({'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "pixel_read", "pixel_read", "get_composite_rect", "extension", Stage.INSPECT,
        effect="read", intent_group="pixels",
        distinction="A rectangle of visible composite pixels.",
        resources=locks.lock_read,
        terms=("读取合成区域", "可见合成区域", "composite rectangle", "visible region"),
        examples=({'region': {'width': 8, 'height': 8}},),
    ),
    # sprite_map
    ToolSpec(
        "sprite_map", "sprite_map", "draw_sprite_maps", "core", Stage.DRAW,
        effect="edit_project", intent_group="pixels",
        distinction=("Write grids with a shared or per-map palette. Start with silhouette and large color planes; "
                     "attach inline review at native size before detailing."),
        resources=locks.lock_edit_review,
        terms=("绘制", "修改", "局部修补", "擦除", "批量", "字符网格", "色板同步", "pixel grid", "patch", "sprite map",
               "写入并预览", "粗稿预览", "画完直接预览", "draw and preview", "write and preview", "rough preview", "inline review"),
        examples=(
            {
                "frame_index": 1,
                "palette": {"T": "#99E5CF", "L": "#439BA3", "R": "#334B78"},
                "maps": [{
                    "layer_name": ["base"], "x": 1, "y": 1,
                    "rows": ["...TT...", ".TTTTTT.", "LTTTTTTR", "LLLTTRRR", "LLLLRRRR", "LLLLRRRR", ".LLLRRR.", "...LR..."],
                }],
                "review": _ITEM_REVIEW,
            },
            {"maps": [{"layer_name": "ink", "frame_index": 1, "rows": ["B."], "palette": {"B": "#F2C48D"},
                       "erase_transparent": True, "create_if_missing": False}]},
            {"maps": [{"layer_name": ["base"], "frame_index": 1, "x": 4, "y": 3, "rows": ["...", "..."],
                       "palette": {}, "erase_transparent": True, "create_if_missing": False}]},
            {
                "palette": {"A": "#8B5A2B", "B": "#F2C48D"},
                "sync_palette": True,
                "maps": [
                    {"layer_name": "base", "frame_index": 1, "x": 6, "y": 6, "rows": [".AA.", "AAAA", ".AA."]},
                    {"layer_name": "shine", "frame_index": 1, "x": 7, "y": 6, "rows": ["BB"]},
                ],
            },
        ),
    ),
    ToolSpec(
        "sprite_map", "sprite_map", "get_sprite_map", "core", Stage.INSPECT,
        effect="read", intent_group="pixels",
        distinction=("Read a cel, composite or raster grid. To locate differences, read the same region of the PNG "
                     "and project (composite=true) with a shared palette. For target status use dry_run=true on "
                     "export_minecraft_texture or export_static_textures."),
        resources=locks.lock_read,
        terms=(*_PNG_COMPARISON_TERMS, "对比 PNG", "像素差异", "pixel differences", "读取网格", "读取字符网格",
               "参考图", "字符画", "reference image", "read grid", "character map", "png"),
        examples=(
            {"filename": "D:/art/vanilla_potion.png"},
            {"filename": "D:/art/potion.aseprite", "composite": True, "frame_index": 1,
             "region": {"width": 16, "height": 16}, "palette": {"A": "#6DC2CA"}},
            {"layer_name": ["base"], "frame_index": 1, "region": {"width": 16, "height": 16}},
        ),
    ),
    # review
    ToolSpec(
        "review", "review", "review_frame", "core", Stage.REVIEW,
        effect="read", intent_group="review",
        effect_note="Only save_preview_to persists a PNG.",
        distinction=("Preview an existing frame or image; compare a snapshot with before_id. Inventory backgrounds: "
                     "mc_slot_frame (beveled), mc_slot (flat), mc_hud or mc_dark. For a preview while writing, "
                     "use draw_sprite_maps.review."),
        resources=locks.lock_frame_review,
        exclusive_arguments=(REVIEW_LAYER_SELECTION, REVIEW_BASELINE, REVIEW_BATCH_BASELINE),
        terms=(
            "审阅", "预览", "复核", "查看图片", "外部图片", "参考图", "PNG预览", "快照差异", "快照对比", "背景预览", "网格刻度", "preview",
            "png preview", "reference image", "snapshot diff", "before_id", "hud",
            *_ITEM_TERMS, "物品栏", "物品栏预览", "物品图标预览", "物品槽外观", "inventory slot", "inventory preview", "mc_slot_frame",
        ),
        examples=(
            _ITEM_REVIEW,
            {"frame_index": 1, "layer_name": ["shine"],
             "region": {"x": 7, "y": 6, "width": 2, "height": 1}, "palette": {"B": "#F2C48D"}},
            {"frame_index": 1, "layer_names": [["wood_body"], ["outline"]], "preview_mode": "both"},
            {"frame_index": 1, "preview_scale": "auto", "grid_mode": "none", "thumbnail_sizes": ["native"],
             "backgrounds": ["mc_dark", "mc_slot"], "diagnostic_views": ["grayscale", "silhouette"]},
            {"frame_index": 1, "backgrounds": ["mc_hud", "mc_slot", "checker"],
             "show_grid": True, "grid_mode": "none", "save_preview_to": "D:/art/preview.png"},
            {"frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"],
             "grid_mode": "none", "preview_scale": "auto", "thumbnail_sizes": ["native", 32]},
            {"frame_index": 1, "preview_scale": "auto", "diagnostic_views": ["silhouette", "grayscale"],
             "tile_preview": True, "grid_mode": "none"},
        ),
    ),
    ToolSpec(
        "review", "review", "review_contact_sheet", "core", Stage.REVIEW,
        effect="read", intent_group="review",
        effect_note="Only save_preview_to persists a PNG.",
        distinction="Arrange multiple files, frames or slices side by side.",
        resources=locks.lock_contact_sheet,
        exclusive_arguments=(CONTACT_SHEET_SOURCE, CONTACT_SHEET_FILE_PATHS, CONTACT_SHEET_SIZE),
        terms=(
            "拼图", "联系表", "横排", "并排", "套装对比", "多图对比", "参考图", "多帧对比", "切片对比", "PNG预览", "contact sheet",
            "side by side", "compare", "hud", "reference image", "png preview",
        ),
        examples=(
            {"frame_indices": [1, 2], "scale": "auto"},
            {"filenames": ["small.aseprite", "large.aseprite"], "panel_size": 256},
            {
                "filenames": ["D:/art/potion.aseprite", "D:/art/splash_potion.aseprite", "D:/art/vanilla_potion.png"],
                "backgrounds": ["mc_hud", "mc_slot"],
                "scale": 8,
            },
            {
                "filename": "D:/art/coin.aseprite",
                "frame_indices": [1, 2, 3, 4],
                "backgrounds": ["checker"],
            },
        ),
    ),
    ToolSpec(
        "review", "minecraft", "review_minecraft_model", "extension", Stage.REVIEW,
        effect="read", intent_group="minecraft_model", resources=None,
        exclusive_arguments=(_REVIEW_MODEL_SHAPE,),
        unknown_argument_hints=_MODEL_TEXTURE_SIZE_HINTS,
        distinction="Review static Java boxes, embedded project specs, or model JSON with flexible cameras, UV diagnostics and Alpha.",
        effect_note="Only save_preview_to persists PNGs.",
        terms=(*_MODEL_TERMS, *_PREVIEW_3D_TERMS, "预览非完整方块", "预览玻璃", "预览半透明方块", "审阅模型",
               "读取模型", "模型JSON", "UV展开", "UV线框", "静态方块模型", "UV拉伸", "像素密度", "共面重叠",
               "自定义视角", "正面视角", "front_facing", "custom_views", "texel density", "uv distortion", "z-fighting",
               "review minecraft model", "preview glass", "preview minecraft model", "model json", "uv overlay", "uv map"),
        examples=(
            {"preset": "slab"},
            {"elements": [{"to": [16, 8, 16]}]},
            {"model_path": "D:/mod/src/main/resources/assets/example/models/block/pot.json", "uv_overlay": True},
        ),
    ),
    ToolSpec(
        "canvas", "minecraft", "update_minecraft_model", "extension", Stage.EDIT,
        effect="edit_project", intent_group="minecraft_model", resources=None,
        exclusive_arguments=(_REVIEW_MODEL_SHAPE,),
        distinction="Update an existing Minecraft model project's geometry, UVs, front_facing, and UV guide while preserving painted slot artwork.",
        terms=(*_MODEL_TERMS, "更新模型", "修改模型几何", "更新模型规格", "保留材质改结构", "刷新UV引导",
               "update minecraft model", "revise model geometry", "preserve textures", "front_facing"),
        examples=(
            {"elements": [{"from": [0, 0, 0], "to": [16, 8, 16]}]},
            {"front_facing": "south"},
        ),
    ),
    ToolSpec(
        "review", "minecraft", "review_minecraft_block", "extension", Stage.REVIEW,
        effect="read", intent_group="minecraft_block", resources=None,
        distinction="Inspect opaque full cube UVs, orthographic corners, 3x3 walls and seams from named groups or a square PNG.",
        effect_note="Only save_preview_to persists PNGs.",
        terms=(*_BLOCK_TERMS, *_PREVIEW_3D_TERMS, "预览方块", "方块审阅", "方块预览", "方块墙", "拼缝", "审阅方块", "minecraft block review", "review minecraft block",
               "cube preview", "block wall", "cube seams", "preview minecraft block"),
        examples=({"filename": "stone.aseprite", "wall_modes": ["tile", "array"], "seam_preview": True},),
    ),
    ToolSpec(
        "review", "minecraft", "review_minecraft_plant", "extension", Stage.REVIEW,
        effect="read", intent_group="minecraft_plant",
        effect_note="Only save_preview_to persists PNGs.",
        distinction="Preview single-block Minecraft Java plants/crops on cross or crop 3D models across growth stages (read-only).",
        resources=None,
        exclusive_arguments=(TEXTURE_FRAME_SELECTION,),
        terms=(
            "预览植物", "预览作物", "预览植株", "审阅作物", "审阅植物", "审阅植株", "植株审阅", "植物预览", "植株预览", "作物审阅", "作物预览", "生长阶段预览", "交叉模型", "井字模型",
            "成片种植", *_PLANT_TERMS, *_PREVIEW_3D_TERMS, "review minecraft plant", "preview minecraft plant",
            "plant review", "crop review", "growth stages", "plant cluster",
        ),
        examples=(
            {"filename": "D:/art/tomato.aseprite"},
            {
                "filename": "D:/art/tomato.aseprite",
                "model_templates": ["crop"],
                "ground": "farmland",
                "cluster": True,
            },
        ),
    ),
    # transform
    ToolSpec(
        "transform", "transform", "flip_layer", "extension", Stage.EDIT,
        effect="edit_project", intent_group="transform",
        distinction="Reflect layer pixels.",
        terms=('翻转图层', 'flip layer'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "transform", "transform", "rotate_layer", "extension", Stage.EDIT,
        effect="edit_project", intent_group="transform",
        distinction="Rotate layer pixels.",
        terms=('旋转图层', 'rotate layer'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "transform", "transform", "resize_canvas", "extension", Stage.EDIT,
        effect="edit_project", intent_group="transform",
        distinction="Change the canvas dimensions.",
        terms=('调整画布', 'resize canvas'),
        examples=({'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "transform", "transform", "crop_canvas", "extension", Stage.EDIT,
        effect="edit_project", intent_group="transform",
        distinction="Crop the entire project canvas to a rectangle in place (keeps layers).",
        terms=('裁剪画布', '裁剪精灵', 'crop canvas', 'crop sprite'),
        examples=({'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    # layers
    ToolSpec(
        "layers", "layers", "delete_layer", "core", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Remove a layer and its cels.",
        terms=("删除图层", "移除图层", "delete layer", "remove layer"),
        examples=({"layer_name": "guide"},),
    ),
    ToolSpec(
        "layers", "layers", "rename_layer", "core", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Change a layer name.",
        terms=("重命名图层", "图层改名", "rename layer"),
        examples=({"layer_name": "ink", "new_name": "lines"},),
    ),
    ToolSpec(
        "layers", "layers", "duplicate_layer", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layer_copy",
        distinction="Duplicate within one project.",
        terms=("同文件复制图层", "duplicate layer"),
        examples=({'layer_name': 'ink'},),
    ),
    ToolSpec(
        "layers", "layers", "reorder_layer", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Change the stacking order.",
        terms=('调整图层顺序', 'layer order'),
        examples=({'layer_name': 'ink', 'position': 2},),
    ),
    ToolSpec(
        "layers", "layers", "set_layer_blend_mode", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Set how a layer blends with those below.",
        terms=('混合模式', 'blend mode'),
        examples=({'layer_name': 'ink', 'mode': 'multiply'},),
    ),
    ToolSpec(
        "layers", "layers", "merge_layer_down", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Combine a layer with its lower neighbor.",
        terms=('向下合并', 'merge down'),
        examples=({'layer_name': 'ink'},),
    ),
    ToolSpec(
        "layers", "layers", "flatten_sprite", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layers",
        distinction="Collapse the project to a single layer.",
        terms=('合并图层', 'flatten sprite'),
        examples=({},),
    ),
    # selection
    ToolSpec(
        "selection", "selection", "move_region", "extension", Stage.EDIT,
        effect="edit_project", intent_group="selection",
        distinction="Move a pixel rectangle.",
        terms=('移动区域', 'move region'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'dest_x': 6, 'dest_y': 6},
        ),
    ),
    ToolSpec(
        "selection", "selection", "copy_region", "extension", Stage.EDIT,
        effect="edit_project", intent_group="selection",
        distinction="Copy a pixel rectangle within or across frames.",
        terms=('复制区域', 'copy region'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'dest_x': 6, 'dest_y': 6},
        ),
    ),
    ToolSpec(
        "selection", "selection", "erase_region", "extension", Stage.EDIT,
        effect="edit_project", intent_group="selection",
        distinction="Clear a pixel rectangle.",
        terms=('擦除区域', 'erase region'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "selection", "selection", "erase_color", "extension", Stage.EDIT,
        effect="edit_project", intent_group="selection",
        distinction="Clear pixels matching a color.",
        terms=('擦除颜色', 'erase color'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'color': '#123456'},),
    ),
    # fx
    ToolSpec(
        "fx", "fx", "replace_color", "extension", Stage.EDIT,
        effect="edit_project", intent_group="fx",
        distinction="Replace pixels matching a color.",
        terms=("换色", "替换颜色", "recolor"),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'from_color': '#123456', 'to_color': '#654321'},
        ),
    ),
    ToolSpec(
        "fx", "fx", "draw_dither_detail", "extension", Stage.EDIT,
        effect="edit_project", intent_group="dither",
        distinction="Overlay one color on existing pixels.",
        terms=("抖动", "纹理", "质感", "噪点", "bayer"),
        examples=({
        "layer_name": "body", "frame_index": 1, "x": 4, "y": 4,
        "width": 8, "height": 8, "color": "#F2C48D", "density": 0.5,
    },),
    ),
    # analysis
    ToolSpec(
        "analysis", "review", "render_onion_skin", "extension", Stage.REVIEW,
        effect="read", intent_group="review",
        effect_note="Only save_preview_to persists PNGs.",
        distinction="Overlay neighboring frames to judge motion.",
        resources=locks.lock_frame_review,
        terms=("洋葱皮", "残影", "动画连续性", "onion"),
        examples=({'frame_index': 2, 'scale': 4}, {'frame_index': 2, 'save_preview_to': 'onion.png'}),
    ),
    ToolSpec(
        "analysis", "analysis", "compare_frames", "extension", Stage.INSPECT,
        effect="read", intent_group="review",
        distinction="Compare visible pixels of two timeline frames.",
        resources=locks.lock_read,
        terms=("帧差", "帧差异", "对比帧", "帧间差异", "两帧对比", "compare frames", "timeline diff", "frame difference"),
        examples=({'frame_a': 1, 'frame_b': 2},),
    ),
    ToolSpec(
        "analysis", "analysis", "get_color_stats", "core", Stage.INSPECT,
        effect="read", intent_group="palette",
        distinction="Count colors actually used in the image.",
        resources=locks.lock_read,
        terms=(
            "实际用色", "颜色统计", "用色统计", "参考图", "色频", "color statistics", "color histogram", "reference image",
            "png",
        ),
        examples=({"filename": "D:/art/vanilla_potion.png", "top": 16},),
    ),
    # script
    ToolSpec(
        "script", "script", "run_lua_script", "core", Stage.ESCAPE_HATCH,
        effect="escape_hatch", intent_group="script",
        resources=locks.lock_edit_review,
        distinction="Execute trusted Lua with host access.",
        terms=("脚本", "执行脚本", "运行脚本", "lua script"),
        examples=(
            {"script": "print(app.version)"},
            {
                "script": (
                    "local s = app.activeSprite\nlocal layer = s.layers[1]\n"
                    "local cel = layer:cel(1) or s:newCel(layer, 1, Image(1, 1, s.colorMode), Point(0, 0))\n"
                    "cel.image:putPixel(0, 0, app.pixelColor.rgba(255, 255, 255, 255))"
                ),
                "auto_save": True, "review": {"frame_index": 1, "preview_scale": "auto"},
            },
        ),
    ),
    # native_fx
    ToolSpec(
        "native_fx", "palette", "extract_palette", "core", Stage.INSPECT,
        effect="conditional_write", intent_group="palette",
        effect_note="Writes the palette on native projects. External rasters are read-only.",
        distinction="Quantize colors to a palette.",
        resources=locks.lock_palette_extraction,
        terms=("提取色板", "提取调色板", "量化色板", "参考图", "extract palette", "quantize colors", "reference image", "png"),
        examples=({"filename": "D:/art/vanilla_potion.png", "max_colors": 16},),
    ),
    # sprite_map
    ToolSpec(
        "sprite_map", "sprite_map", "create_layered_sprite", "extension", Stage.INIT,
        effect="edit_project", intent_group="sprite_map",
        resources=locks.lock_create,
        distinction=("Split a visible composite grid by symbol into simple top-level layers. "
                     "Use create_canvas and draw_sprite_maps for groups or overlapping parts."),
        terms=("复合网格", "拆分复合网格", "拆分层", "按字符分层", "composite grid", "split by symbol"),
        examples=({
        "filename": "D:/art/coin.aseprite",
        "rows": [".SS.", "SBB.", ".OO."],
        "palette": {"B": "#8B5A2B", "S": "#F2C48D", "O": "#2A1810"},
        "layers": [
            {"name": "base", "mapping": {"B": "B"}},
            {"name": "shine", "mapping": {"S": "S"}},
            {"name": "outline", "mapping": {"O": "O"}},
        ],
        "sync_palette": True,
    },),
    ),
    # export
    ToolSpec(
        "export", "export", "export_atlas", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Export a flattened PNG atlas and UV JSON manifest for named slices (no layers).",
        resources=None,
        terms=("命名切片", "图集导出", "UV 清单", "atlas", "manifest"),
        examples=({"output_filename": "atlas.png", "data_filename": "atlas.json", "slice_names": ["button"]},),
    ),
    ToolSpec(
        "export", "export", "export_spritesheet", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Pack timeline frames into a flattened PNG sheet (no layers).",
        resources=None,
        terms=("精灵表", "图集导出", "spritesheet", "atlas"),
        examples=({"output_filename": "D:/art/sheet.png", "sheet_type": "horizontal", "scale": 1},),
    ),
    ToolSpec(
        "export", "export", "export_layers", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Export individual layers as separate full-canvas PNGs (flattened per layer).",
        resources=None,
        terms=("分图层导出", "导出图层", "split layers"),
        examples=({"output_directory": "D:/art/layers"},),
    ),
    ToolSpec(
        "export", "export", "export_group_sprites", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Export flattened PNG per group child cropped to visible bounds (drops padding, no layers).",
        resources=None,
        terms=("隔离导出", "分组散图", "group sprite export"),
        examples=({"container_group": ["icons"], "targets": [{"layer_name": "button", "output_filename": "button.png"}]},),
    ),
    ToolSpec(
        "export", "export", "export_animation_gifs", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Export animated GIF per group or slice (flattened, no layers).",
        resources=None,
        exclusive_arguments=GIF_FRAME_SELECTION,
        terms=(
            "按切片导出 GIF", "按图层组导出 GIF", "切片动画", "分组动画导出", "放大 GIF 预览",
            "export gif slice", "export group gif", "animated gif", "scaled gif preview",
        ),
        examples=(
            {"tag_name": "walk", "targets": [{"slice_name": "hero", "output_filename": "hero.gif"}]},
            {"targets": [
                {"group_path": ["hero"], "slice_name": "hero_slot", "output_filename": "hero.gif",
                 "preview": {"output_filename": "hero-preview.gif", "scale": 4}},
                {"group_path": ["variants", "rival"], "output_filename": "rival.gif"},
            ]},
        ),
    ),
    ToolSpec(
        "export", "analysis", "inspect_gif", "extension", Stage.INSPECT,
        effect="read", intent_group="export",
        resources=locks.lock_read,
        distinction="Read encoded frame timing and loop metadata.",
        terms=("GIF 元数据", "inspect gif frames", "gif frame duration"),
        examples=({"filename": "hero.gif"},),
    ),
    ToolSpec(
        "export", "minecraft", "export_slices_to_minecraft", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="delivery",
        distinction="Use slice names as Minecraft texture names and write empty .png.mcmeta files by default.",
        resources=None,
        terms=("套装纹理", "套装切片导出", "Minecraft 切片", "minecraft slices", "minecraft item set", "export slices to minecraft"),
        examples=({
        "filename": "D:/art/armor.aseprite",
        "output_directory": "D:/art/textures/item",
        "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"],
    },),
    ),
    ToolSpec(
        "export", "minecraft", "export_minecraft_gui_sprites", "extension", Stage.EXPORT,
        effect="write_artifact", intent_group="nine_slice",
        distinction="Export flattened PNG + gui.scaling .mcmeta per nine-slice at fixed slice bounds (no layers).",
        resources=None,
        terms=(
            "原版GUI", "九宫格", "九宫格导出", "导出九宫格", "GUI导出", "gui.scaling", "minecraft gui", "gui sprites",
            "nine slice", "9-slice", "export gui slice",
        ),
        examples=({
            "output_directory": "assets/minecraft/textures/gui/sprites",
            "targets": [{"slice_name": "BUTTON", "resource_path": "widget/button"}],
        },),
    ),
    # animation
    ToolSpec(
        "animation", "animation", "offset_cel_positions", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Shift cels by the same relative offset.",
        terms=("批量偏移", "整体移动", "nudge", "offset"),
        exclusive_arguments=(OFFSET_LAYER_SELECTION,),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'dx': 2, 'dy': -1},
            {'layer_names': [["calico", "head"], ["tabby", "head"]], 'start_frame': 4, 'end_frame': 5, 'dx': 0, 'dy': 1},
        ),
    ),
    ToolSpec(
        "animation", "animation", "tween_cel_positions_eased", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Interpolate cel positions. Set easing='linear' for constant speed.",
        terms=("补间", "位移补间", "线性补间", "缓动补间", "平滑移动", "easing", "tween", "linear tween"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_x': 0, 'start_y': 0, 'end_x': 4, 'end_y': 0, 'easing': 'linear'},
        ),
    ),
    ToolSpec(
        "animation", "animation", "oscillate_cel_positions", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Move cels periodically.",
        terms=("呼吸动画", "漂浮", "正弦摆动", "bob", "float", "oscillate"),
        examples=({'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "animation", "tween_cel_opacity_eased", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Interpolate cel opacity.",
        terms=("淡入淡出", "透明度补间", "fade", "opacity"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_opacity': 255, 'end_opacity': 64},
        ),
    ),
    ToolSpec(
        "animation", "animation", "tween_cel_scale_eased", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation",
        distinction="Interpolate cel size around an anchor.",
        terms=("缩放补间", "伸缩动画", "scale", "tween"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_scale': 1.0, 'end_scale': 2.0},
        ),
    ),
    # preview
    ToolSpec(
        "preview", "preview", "start_preview_server", "extension", Stage.UTILITY,
        effect="session", intent_group="preview",
        resources=locks.lock_preview_service,
        distinction="Serve a local directory for this session.",
        terms=("网页预览", "本地预览", "http", "preview server"),
        examples=({'port': 8000},),
    ),
    ToolSpec(
        "preview", "preview", "stop_preview_server", "extension", Stage.UTILITY,
        effect="session", intent_group="preview",
        resources=locks.lock_preview_service,
        distinction="Stop this session's preview on a port.",
        terms=("停止预览", "preview server"),
        examples=({'port': 8000},),
    ),
    # scene
    ToolSpec(
        "scene", "scene", "merge_sprites_as_frames", "extension", Stage.INIT,
        effect="edit_project", intent_group="timeline_merge", resources=locks.lock_timeline_merge,
        distinction="Create a layered timeline from ordered native projects, one selected frame per source.",
        terms=("merge projects as frames", "merge sprites", "merge sprites as frames", "合并时间轴", "把多个工程合并成帧",
               "多工程合并", "合并工程为帧", "合并生长帧"),
        examples=({"filename": "growth.aseprite", "tag_name": "growth",
                   "sources": [{"filename": "seed.aseprite"}, {"filename": "flower.aseprite"}]},),
    ),
    ToolSpec(
        "scene", "scene", "copy_layers_between_sprites", "extension", Stage.EDIT,
        effect="edit_project", intent_group="layer_copy",
        distinction="Copy selected layers into consecutive destination frames. Other frames stay intact.",
        resources=locks.lock_layer_copy,
        terms=(
            "跨文件", "复制图层", "复用图层", "同步图层",
            "copy layer", "between files", "cross sprite", "copy frames between sprites", "跨工程复制帧",
        ),
        examples=({
            "source_filename": "D:/art/potion.aseprite",
            "target_filename": "D:/art/splash_potion.aseprite",
            "layer_names": [["bottle_back"], ["bottle_front"]],
        },),
    ),
    # quality
    ToolSpec(
        "quality", "quality", "ensure_layers_present", "extension", Stage.EDIT,
        effect="edit_project", intent_group="animation_quality",
        distinction="Fill missing cels.",
        terms=("补齐帧", "补齐画格", "补齐cel", "fill missing cels"),
        examples=({"layer_names": ["ink"], "start_frame": 1},),
    ),
    ToolSpec(
        "quality", "quality", "inspect_pixel_quality", "extension", Stage.INSPECT,
        effect="read", intent_group="review",
        distinction=("Image quality: isolated counts fully opaque pixels with no identical RGBA neighbor in 8 directions. "
                     "Check samples for intentional highlights. Request components for connected islands (alpha > 0). "
                     "Use review_frame for inventory appearance."),
        resources=locks.lock_read,
        terms=(
            *_ITEM_TERMS, "检查物品", "图像质量", "无同色邻居", "无同色邻居的独立不透明像素", "独立像素岛", "no same-color neighbor",
            "像素体检", "质量检查", "检查质量", "半透明", "透明度", "杂点", "孤立像素", "连通区域", "悬空像素", "外轮廓", "边缘颜色", "接缝", "平铺", "无缝", "相对接缝", "对称", "视觉明度", "明度跨度",
            "pixel quality", "quality check", "transparency", "alpha", "edge colors", "connected components", "islands", "floating pixels",
            "seam", "seamless", "tiling", "repeat", "relative seam", "symmetry", "isolated pixels", "luminance",
        ),
        examples=({"frame_index": 1, "checks": list(REVIEW_QUALITY_CHECKS)},
                  {"checks": ["alpha", "components"], "sample_limit": 4},
                  {"checks": ["seams", "symmetry"],
                    "symmetry_axis": {"orientation": "vertical", "coordinate": 7.5}},
                  {"checks": ["luminance"]}),
    ),
    ToolSpec(
        "quality", "quality", "clean_isolated_pixels", "extension", Stage.EDIT,
        effect="edit_project", intent_group="quality",
        distinction=("Edit one cel only after checking coordinates. Replace confirmed noise with the dominant 4-neighbor "
                     "color; protect_diagonals=true preserves diagonal matches. This is separate from the isolated metric."),
        terms=("杂点清理", "替换孤立噪声", "clean isolated pixels", "speckle"),
        examples=({"layer_name": ["ink"], "frame_index": 1, "region": {"x": 1, "y": 1, "width": 8, "height": 8}},),
    ),
    ToolSpec(
        "quality", "quality", "validate_scene", "extension", Stage.INSPECT,
        effect="read", intent_group="animation_quality",
        distinction="Check required layers and frame coverage.",
        resources=locks.lock_read,
        terms=("场景校验", "检查缺失图层", "缺失图层", "validate scene", "missing layers", "qa"),
        examples=({"required_layers": ["ink"], "start_frame": 1},),
    ),
    ToolSpec(
        "quality", "quality", "audit_animation", "extension", Stage.INSPECT,
        effect="read", intent_group="animation_quality",
        distinction="Report layer overlap across frame ranges.",
        resources=locks.lock_read,
        terms=("动画审计", "重叠检查", "动画检查", "audit animation", "overlap"),
        examples=(
            {"layer_frame_ranges": [{"layer": ["art", "ink"], "ranges": [[1, 4]]}], "report_cels": True},
        ),
    ),
    ToolSpec(
        "quality", "quality", "animation_sanitize", "extension", Stage.EDIT,
        effect="conditional_write", intent_group="animation_quality",
        effect_note="Writes the project unless report_only=true.",
        distinction="Repair animation structure or report proposed fixes.",
        terms=("动画修复", "清理帧", "图层重排", "sanitize", "repair animation"),
        examples=({'report_only': True},),
    ),
    # drawing
    ToolSpec(
        "drawing", "drawing", "draw_geometry", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Draw paths or polygons with optional slice clipping.",
        terms=("批量绘图", "几何绘制", "多边形", "路径", "折线", "polygon", "polyline", "path", "batch geometry", "batch drawing"),
        examples=(
            {"frame_index": 1, "operations": [
                {"kind": "path", "layer_name": "ink", "points": [{"x": 1, "y": 1}, {"x": 5, "y": 5}]},
            ]},
            {"frame_index": 1, "operations": [
                {"kind": "polygon", "layer_name": "ink", "points": [{"x": 1, "y": 1}, {"x": 5, "y": 5}, {"x": 5, "y": 1}]},
            ]},
            {"frame_index": 1, "operations": [
                {"kind": "polygon", "layer_name": "quill", "fill": True, "color": "#65726A",
                 "points": [{"x": 39, "y": 36}, {"x": 58, "y": 17}, {"x": 59, "y": 22}, {"x": 49, "y": 33}]},
                {"kind": "path", "layer_name": "quill", "color": "#D2AB64",
                 "points": [{"x": 38, "y": 39}, {"x": 45, "y": 33}, {"x": 55, "y": 22}]},
            ]},
        ),
    ),
    ToolSpec(
        "drawing", "drawing", "draw_bevel_panel", "extension", Stage.DRAW,
        effect="edit_project", intent_group="drawing",
        distinction="Draw a beveled UI panel.",
        terms=("UI面板", "斜角", "物品槽", "窗体框架", "按钮面板", "gui", "panel", "bevel", "mc_slot", "mc_panel"),
        examples=(
            {"layer_name": "slots", "frame_index": 1, "x": 7, "y": 7, "width": 18, "height": 18, "preset": "mc_slot"},
            {"layer_name": "window", "frame_index": 1, "x": 0, "y": 0, "width": 64, "height": 48, "preset": "mc_panel"},
        ),
    ),
    ToolSpec(
        "drawing", "drawing", "draw_nine_slice_panel", "extension", Stage.DRAW,
        effect="edit_project", intent_group="nine_slice",
        distinction="Draw a resized panel onto a cel from a centered slice.",
        resources=locks.lock_panel,
        terms=(
            "九宫格", "九宫格绘制", "绘制九宫格", "拉伸面板", "平铺面板", "UI面板", "nine slice", "9-slice", "9-patch", "panel",
            "gui",
        ),
        examples=(
            {
                "layer_name": "dialog", "frame_index": 1, "x": 4, "y": 4, "width": 48, "height": 28,
                "slice_name": "panel", "source_filename": "D:/art/ui_template.aseprite", "fill_mode": "tile",
            },
        ),
    ),
    # fx
    ToolSpec(
        "fx", "fx", "outline_cel", "extension", Stage.EDIT,
        effect="edit_project", intent_group="outline",
        distinction="Paint an outer cel outline with optional diagonals and inner notch shading.",
        terms=("描边", "轮廓", "外框", "outline", "border", "stroke"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "color": "#1E1428", "include_diagonals": False},
        ),
    ),
    ToolSpec(
        "fx", "fx", "drop_shadow", "extension", Stage.EDIT,
        effect="edit_project", intent_group="fx",
        distinction="Add an offset shadow to a cel.",
        terms=("投影", "落影", "阴影", "drop shadow", "cast shadow", "clipped shadow"),
        examples=({"layer_name": "quill_pen", "frame_index": 1, "shadow_layer": "quill_shadow",
                     "dx": 1, "dy": 3, "color": "#231A1480", "clip_to_layer": "frame_base"},),
    ),
    ToolSpec(
        "fx", "fx", "adjust_hsl", "extension", Stage.EDIT,
        effect="edit_project", intent_group="color_adjustment",
        distinction="Shift cel hue, saturation and lightness.",
        terms=("色相", "色相偏移", "色相调整", "饱和度", "调色", "hue", "saturation", "hsl"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "hue_shift": -15, "saturation_shift": 10, "lightness_shift": 8},
        ),
    ),
    ToolSpec(
        "fx", "fx", "apply_dither_gradient", "extension", Stage.DRAW,
        effect="edit_project", intent_group="dither",
        distinction="Dither a transition.",
        terms=("抖动", "渐变", "过渡", "bayer", "gradient"),
        examples=({
        "layer_name": "base", "frame_index": 1, "x": 0, "y": 0,
        "width": 16, "height": 16, "color_start": "#306082", "color_end": "#5FCDE4", "horizontal": False,
    },),
    ),
    ToolSpec(
        "fx", "fx", "apply_dither_pattern", "extension", Stage.DRAW,
        effect="edit_project", intent_group="dither",
        distinction="Fill with a two-color pattern.",
        terms=("抖动", "纹理", "质感", "棋盘格", "bayer", "pattern"),
        examples=({
        "layer_name": "base", "frame_index": 1, "x": 2, "y": 2,
        "width": 12, "height": 12, "color_a": "#5B6EE1", "color_b": "#639BFF", "density": 0.5,
    },),
    ),
    # slices
    ToolSpec(
        "slices", "slices", "create_group_slices", "extension", Stage.EDIT,
        effect="edit_project", intent_group="slices",
        distinction="Create slices cropped to each child's visible pixel bounds (drops transparent padding).",
        terms=("分组切片", "生成切片", "可见边界切片", "create slices from group"),
        examples=({"container_group": ["icons"], "targets": [{"layer_name": "button", "slice_name": "BUTTON"}]},),
    ),
    ToolSpec(
        "slices", "slices", "create_slice", "extension", Stage.EDIT,
        effect="edit_project", intent_group="nine_slice",
        distinction="Define a fixed named rectangle preserving transparent padding.",
        terms=("切片", "命名切片", "创建切片", "固定画框", "九宫格", "slice", "nine slice", "9-slice"),
        examples=({"name": "cat_helmet", "x": 0, "y": 0, "width": 16, "height": 16},),
    ),
    ToolSpec(
        "slices", "slices", "set_slice_center", "extension", Stage.EDIT,
        effect="edit_project", intent_group="nine_slice",
        distinction="Set the stretchable center on an existing slice.",
        terms=("九宫格", "切片中心", "设置中心", "slice center", "nine slice", "9-slice", "9-patch"),
        examples=({"name": "panel", "x": 1, "y": 1, "width": 6, "height": 6},),
    ),
    ToolSpec(
        "slices", "slices", "set_slice_pivot", "extension", Stage.EDIT,
        effect="edit_project", intent_group="slices",
        distinction="Set the slice anchor.",
        terms=("锚点", "轴心", "pivot"),
        examples=({'name': 'panel', 'x': 4, 'y': 4},),
    ),
    ToolSpec(
        "slices", "slices", "list_slices", "extension", Stage.INSPECT,
        effect="read", intent_group="slices",
        resources=locks.lock_read,
        distinction="Read slice bounds, centers and pivots.",
        terms=("查看切片", "切片列表", "slice"),
        examples=({},),
    ),
    ToolSpec(
        "slices", "slices", "delete_slice", "extension", Stage.EDIT,
        effect="edit_project", intent_group="slices",
        distinction="Remove slice metadata.",
        terms=("删除切片", "slice"),
        examples=({'name': 'panel'},),
    ),
    # tilemap
    ToolSpec(
        "tilemap", "tilemap", "create_tilemap_layer", "extension", Stage.EDIT,
        effect="edit_project", intent_group="tilemap",
        distinction="Create a layer with a tile grid.",
        terms=("瓦片", "瓦片图", "tilemap", "tileset"),
        examples=({'layer_name': 'tiles', 'tile_width': 8, 'tile_height': 8},),
    ),
    ToolSpec(
        "tilemap", "tilemap", "draw_on_tile", "extension", Stage.DRAW,
        effect="edit_project", intent_group="tilemap",
        distinction="Edit pixels shared by placements of one tile.",
        terms=("绘制瓦片", "tilemap"),
        examples=(
            {"layer_name": "tiles", "tile_index": 1, "pixels": [{"x": 0, "y": 0, "color": "#FFFFFF"}]},
        ),
    ),
    ToolSpec(
        "tilemap", "tilemap", "set_tiles", "extension", Stage.EDIT,
        effect="edit_project", intent_group="tilemap",
        distinction="Place tile indices on the map.",
        terms=("铺设瓦片", "tilemap"),
        examples=(
            {'layer_name': 'tiles', 'frame_index': 1, 'tiles': [{'col': 0, 'row': 0, 'tile_index': 0}]},
        ),
    ),
    ToolSpec(
        "tilemap", "tilemap", "get_tile_at", "extension", Stage.INSPECT,
        effect="read", intent_group="tilemap",
        resources=locks.lock_read,
        examples=({"layer_name": "tiles", "frame_index": 1, "col": 0, "row": 0},),
        distinction="Read the tile at one map position.",
        terms=('瓦片', '瓦片索引', 'tile index'),
    ),
    ToolSpec(
        "tilemap", "tilemap", "get_tilemap_info", "extension", Stage.INSPECT,
        effect="read", intent_group="tilemap",
        resources=locks.lock_read,
        examples=({"layer_name": "tiles"},),
        distinction="Read tile dimensions and map size.",
        terms=('瓦片', '瓦片图信息', 'tilemap info'),
    ),
    # text
    ToolSpec(
        "text", "text", "list_text_fonts", "extension", Stage.UTILITY,
        effect="read", intent_group="text",
        resources=locks.lockless,
        distinction="Find fonts available for rendering.",
        terms=("字体列表", "可用字体", "font"),
        examples=({},),
    ),
    ToolSpec(
        "text", "text", "measure_text", "extension", Stage.UTILITY,
        effect="read", intent_group="text",
        resources=locks.lockless,
        distinction="Calculate the text dimensions.",
        terms=("测量文字", "字体尺寸", "text"),
        examples=({'text': 'Play', 'font': 'DejaVu Sans'},),
    ),
    ToolSpec(
        "text", "text", "draw_text", "extension", Stage.DRAW,
        effect="edit_project", intent_group="text",
        distinction="Render text onto a layer.",
        terms=("文字", "写字", "像素字", "文本", "text", "font"),
        examples=(
            {"text": "A", "font": "DejaVu Sans", "x": 0, "y": 0, "layer_name": "label", "frame_index": 1},
        ),
    ),
    # native_fx
    ToolSpec(
        "native_fx", "native_fx", "outline_native", "extension", Stage.EDIT,
        effect="edit_project", intent_group="outline",
        distinction="Use the native filter with a placement and neighborhood matrix.",
        terms=("描边", "轮廓", "外框", "加边", "原生描边", "outline", "border", "stroke", "silhouette", "native outline"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "color": "#1E1428", "place": "outside", "matrix": "circle"},
        ),
    ),
    ToolSpec(
        "native_fx", "native_fx", "adjust_hsl_native", "extension", Stage.EDIT,
        effect="edit_project", intent_group="color_adjustment",
        distinction="Run the native HSL filter on a cel or rectangle.",
        terms=("色相", "饱和度", "调色", "明度", "hue", "saturation", "hsl"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "hue": 15, "saturation": 10, "lightness": 12},
        ),
    ),
    ToolSpec(
        "native_fx", "native_fx", "adjust_brightness_contrast", "extension", Stage.EDIT,
        effect="edit_project", intent_group="native_fx",
        distinction="Adjust light and dark values.",
        terms=("亮度", "对比度", "明暗", "提亮", "变暗", "brightness", "contrast", "darken", "lighten"),
        examples=({"layer_name": "body", "frame_index": 1, "brightness": 15, "contrast": 10},),
    ),
    ToolSpec(
        "native_fx", "native_fx", "invert_colors", "extension", Stage.EDIT,
        effect="edit_project", intent_group="native_fx",
        distinction="Invert colors on a cel or region.",
        terms=("反色", "负片", "invert"),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'region': {'width': 4, 'height': 4}},),
    ),
    ToolSpec(
        "native_fx", "native_fx", "apply_convolution", "extension", Stage.EDIT,
        effect="edit_project", intent_group="native_fx",
        distinction="Filter pixels with a named matrix.",
        terms=("模糊", "锐化", "浮雕", "边缘检测", "滤镜", "卷积", "blur", "sharpen", "emboss", "filter"),
        examples=({"layer_name": "fx", "frame_index": 1, "matrix": "sharpen-3x3"},),
    ),
    ToolSpec(
        "native_fx", "native_fx", "list_convolution_matrices", "extension", Stage.UTILITY,
        effect="read", intent_group="native_fx",
        resources=locks.lockless,
        distinction="Browse available filter names.",
        terms=("滤镜列表", "卷积矩阵", "blur", "sharpen"),
        examples=({},),
    ),
)
TOOL_CATALOG = MappingProxyType({tool.name: tool for tool in _TOOLS})
if len(TOOL_CATALOG) != len(_TOOLS):
    raise ValueError("Duplicate names in the tool catalog")
