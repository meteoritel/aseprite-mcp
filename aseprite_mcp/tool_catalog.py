"""The built-in MCP tool catalog and execution metadata."""

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Literal

from .core import concurrency as locks
from .core.contracts import (
    CONTACT_SHEET_FILE_PATHS,
    CONTACT_SHEET_SOURCE,
    OFFSET_LAYER_SELECTION,
    REVIEW_BASELINE,
    REVIEW_BATCH_BASELINE,
    REVIEW_LAYER_SELECTION,
    ExclusiveArguments,
)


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


@dataclass(frozen=True, slots=True)
class ToolSpec:
    category: str
    name: str
    tier: Literal["core", "extension"]
    stage: Stage
    resources: locks.LockPlanner = locks.lock_write
    role: Literal["default", "inspect", "terminal"] = "default"
    terms: tuple[str, ...] = ()
    examples: tuple[dict, ...] = ()
    exclusive_arguments: tuple[ExclusiveArguments, ...] = ()

    @property
    def invocation(self) -> Literal["direct", "call_tool"]:
        return "direct" if self.tier == "core" else "call_tool"


_TOOLS = (
    # canvas
    ToolSpec(
        "canvas", "create_canvas", "core", Stage.INIT,
        resources=locks.lock_create,
        terms=("建布", "新建画布", "初始化图层", "分组", "嵌套图层", "layer_groups", "套装"),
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
        "canvas", "create_atlas_project", "extension", Stage.INIT,
        resources=locks.lock_atlas_create,
        terms=("PNG 图集迁移", "分区导入", "create atlas project", "import regions"),
        examples=({
            "filename": "D:/art/ui.aseprite", "image_path": "D:/art/ui.png",
            "regions": [{"source": {"x": 0, "y": 0, "width": 16, "height": 16},
                         "layer_path": ["icons", "base"], "slice": {"name": "icon"}}],
        },),
    ),
    ToolSpec("canvas", "add_layer", "core", Stage.EDIT),
    ToolSpec("canvas", "add_group", "core", Stage.EDIT),
    ToolSpec(
        "canvas", "add_frame", "extension", Stage.EDIT,
        terms=('增帧', 'new frame'),
        examples=({},),
    ),
    ToolSpec(
        "canvas", "set_frame_duration", "extension", Stage.EDIT,
        terms=('单帧时长', 'frame duration'),
        examples=({'frame_index': 1, 'duration_ms': 100},),
    ),
    ToolSpec(
        "animation", "set_frame_durations", "extension", Stage.EDIT,
        terms=("批量设置帧时长", "动画定时", "batch frame durations"),
        examples=({"frames": [{"frame_index": 1, "duration_ms": 240}, {"frame_index": 2, "duration_ms": 100}]},),
    ),
    # drawing
    ToolSpec(
        "drawing", "draw_pixels_at", "extension", Stage.DRAW,
        terms=('画像素', 'draw pixels'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'pixels': [{'x': 0, 'y': 0, 'color': '#EFD48B'}]},
        ),
    ),
    ToolSpec(
        "drawing", "draw_line_at", "extension", Stage.DRAW,
        terms=('画线', 'line'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x1': 0, 'y1': 0, 'x2': 5, 'y2': 5},),
    ),
    ToolSpec(
        "drawing", "draw_rectangle_at", "extension", Stage.DRAW,
        terms=('矩形', 'rectangle'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "drawing", "draw_circle_at", "extension", Stage.DRAW,
        terms=('画圆', 'circle'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'center_x': 4, 'center_y': 4, 'radius': 3},),
    ),
    ToolSpec(
        "drawing", "fill_area_at", "extension", Stage.DRAW,
        terms=('油漆桶', 'flood fill'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "drawing", "draw_polygon", "extension", Stage.DRAW,
        terms=('多边形', 'polygon'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'points': [{'x': 1, 'y': 1}, {'x': 5, 'y': 5}, {'x': 5, 'y': 1}]},
        ),
    ),
    ToolSpec(
        "drawing", "draw_path", "extension", Stage.DRAW,
        terms=('路径', 'polyline'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'points': [{'x': 1, 'y': 1}, {'x': 5, 'y': 5}, {'x': 5, 'y': 1}]},
        ),
    ),
    ToolSpec(
        "drawing", "apply_gradient_rect", "extension", Stage.DRAW,
        terms=('渐变填充', 'linear gradient'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'color_start': '#2E1945', 'color_end': '#ECC38B'},
        ),
    ),
    ToolSpec(
        "drawing", "draw_ellipse_at", "extension", Stage.DRAW,
        terms=('椭圆', 'ellipse'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'center_x': 4, 'center_y': 4, 'radius_x': 4, 'radius_y': 3},
        ),
    ),
    # export
    ToolSpec(
        "export", "export_sprite", "core", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
    ),
    ToolSpec(
        "export", "copy_sprite", "extension", Stage.EXPORT,
        resources=locks.lock_sprite_copy,
        terms=('复制工程', 'copy sprite'),
        examples=({'output_filename': 'copy.aseprite'},),
    ),
    ToolSpec(
        "export", "export_frame", "core", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        examples=({"frame_index": 1, "output_filename": "D:/art/mod_icon_256.png", "scale": 4},),
    ),
    ToolSpec(
        "export", "export_tag", "core", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
    ),
    ToolSpec(
        "export", "export_minecraft_texture", "extension", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        terms=("纹理导出", "导出", "mcmeta", "minecraft"),
        examples=(
            {"output_filename": "D:/art/coin.png"},
            {"output_filename": "D:/art/coin.png", "emit_mcmeta": "always"},
            {"output_filename": "D:/art/texture.png", "tag_name": "loop"},
        ),
    ),
    ToolSpec(
        "export", "import_image_as_layer", "core", Stage.EDIT,
        resources=locks.lock_image_import,
        terms=("导入图片", "导入参考图", "import png"),
    ),
    # animation
    ToolSpec("animation", "add_frames", "core", Stage.EDIT),
    ToolSpec("animation", "set_frame_duration_all", "core", Stage.EDIT),
    ToolSpec("animation", "set_layer_visibility", "core", Stage.EDIT),
    ToolSpec(
        "animation", "set_layer_opacity", "extension", Stage.EDIT,
        terms=('图层透明度', 'layer opacity'),
        examples=({'layer_name': 'ink', 'opacity': 128},),
    ),
    ToolSpec(
        "animation", "get_sprite_info", "core", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
    ),
    ToolSpec(
        "animation", "duplicate_frame_range", "extension", Stage.EDIT,
        terms=('复制帧范围', 'duplicate frames'),
        examples=({'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "set_cel_position", "extension", Stage.EDIT,
        terms=('移动画格', 'cel position'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "animation", "create_cel", "extension", Stage.EDIT,
        terms=('新建画格', 'create cel'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "clear_cel", "extension", Stage.EDIT,
        terms=('清除画格', 'clear cel'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "copy_cel", "extension", Stage.EDIT,
        terms=('复制画格', 'copy cel'),
        examples=({'layer_name': 'ink', 'source_frame': 1, 'target_frame': 2},),
    ),
    ToolSpec(
        "animation", "copy_frame", "extension", Stage.EDIT,
        terms=('复制帧', 'copy frame'),
        examples=({'source_frame': 1},),
    ),
    ToolSpec(
        "animation", "propagate_frame_to_range", "extension", Stage.EDIT,
        terms=('传播帧', 'propagate frame'),
        examples=({'source_frame': 1, 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec("animation", "set_tag", "core", Stage.EDIT),
    ToolSpec(
        "animation", "propagate_cels", "extension", Stage.EDIT,
        terms=('传播画格', 'propagate cels'),
        examples=({'layer_names': ['ink'], 'source_frame': 1, 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "delete_frame", "extension", Stage.EDIT,
        terms=('删除帧', 'delete frame'),
        examples=({'frame_index': 1},),
    ),
    ToolSpec(
        "animation", "delete_tag", "extension", Stage.EDIT,
        terms=('删除标签', 'delete tag'),
        examples=({'name': 'loop'},),
    ),
    ToolSpec(
        "animation", "set_cel_opacity", "extension", Stage.EDIT,
        terms=('画格透明度', 'cel opacity'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'opacity': 128},),
    ),
    # palette
    ToolSpec(
        "palette", "get_palette", "core", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("保存色板", "读取调色板"),
    ),
    ToolSpec(
        "palette", "set_palette", "core", Stage.EDIT,
        terms=("设置色板", "调色板"),
    ),
    ToolSpec(
        "palette", "remap_colors_in_cel_range", "extension", Stage.EDIT,
        terms=("批量换色", "跨帧换色", "recolor"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'mappings': [{'from': '#123456', 'to': '#654321'}]},
        ),
    ),
    ToolSpec(
        "palette", "list_palette_presets", "extension", Stage.UTILITY,
        resources=locks.lockless,
        terms=('色板预设', 'palette presets'),
        examples=({},),
    ),
    ToolSpec(
        "palette", "apply_palette_preset", "extension", Stage.EDIT,
        terms=('应用色板', 'apply palette preset'),
        examples=({'preset': 'gameboy'},),
    ),
    ToolSpec(
        "palette", "generate_color_ramp", "core", Stage.UTILITY,
        resources=locks.lockless,
        terms=("色阶", "明暗过渡", "配色", "ramp", "shading"),
        examples=(
            {"base_color": "#6DC2CA", "steps": 5, "hue_shift_degrees": 20, "lightness_range": 0.5},
            {"base_color": "#F4E6D6", "steps": 5, "tone_mode": "cool_shadow", "preserve_endpoint_contrast": True},
        ),
    ),
    ToolSpec(
        "palette", "recolor_by_luminance", "extension", Stage.EDIT,
        terms=("亮度秩换色", "材质换色", "recolor by luminance", "palette swap"),
        examples=({"layer_name": ["body", "ink"], "target_palette": ["#17223B", "#6B99C2", "#E4EBF4"]},),
    ),
    ToolSpec(
        "palette", "quantize_to_palette", "extension", Stage.EDIT,
        terms=('色板量化', 'quantize palette'),
        examples=({},),
    ),
    ToolSpec(
        "palette", "set_color_mode", "extension", Stage.EDIT,
        terms=('色彩模式', 'color mode'),
        examples=({'mode': 'rgb'},),
    ),
    # pixel_read
    ToolSpec(
        "pixel_read", "get_pixel_color", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=('读取像素', 'pixel color'),
        examples=({'x': 0, 'y': 0, 'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "pixel_read", "get_pixels_rect", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=('读取像素区域', 'pixel rectangle'),
        examples=({'x': 0, 'y': 0, 'width': 8, 'height': 8, 'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "pixel_read", "get_composite_pixel", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=('读取合成像素', 'composite pixel'),
        examples=({'x': 0, 'y': 0},),
    ),
    ToolSpec(
        "pixel_read", "get_composite_rect", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=('读取合成区域', 'composite rectangle'),
        examples=({'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    # sprite_map
    ToolSpec(
        "sprite_map", "draw_sprite_map", "core", Stage.DRAW,
        terms=("绘制", "修改", "擦除", "字符网格"),
        examples=({
        "layer_name": ["shine"], "frame_index": 1, "x": 7, "y": 6,
        "rows": ["B."], "palette": {"B": "#F2C48D"},
        "erase_transparent": True, "create_if_missing": False,
    },),
    ),
    ToolSpec(
        "sprite_map", "draw_sprite_maps", "core", Stage.DRAW,
        resources=locks.lock_edit_review,
        terms=("绘制", "修改", "批量", "字符网格", "色板同步"),
        examples=(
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
        "sprite_map", "get_sprite_map", "core", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("读取网格", "参考图", "字符画", "reference", "png"),
        examples=(
            {"filename": "D:/art/vanilla_potion.png"},
            {"layer_name": ["base"], "frame_index": 1, "x": 0, "y": 0, "width": 16, "height": 16},
        ),
    ),
    # review
    ToolSpec(
        "review", "review_frame", "core", Stage.REVIEW,
        resources=locks.lock_frame_review,
        exclusive_arguments=(REVIEW_LAYER_SELECTION, REVIEW_BASELINE, REVIEW_BATCH_BASELINE),
        terms=("审阅", "预览", "复核", "背景预览", "网格刻度", "hud"),
        examples=(
            {"frame_index": 1, "layer_name": ["shine"],
             "region": {"x": 7, "y": 6, "width": 2, "height": 1}, "palette": {"B": "#F2C48D"}},
            {"frame_index": 1, "layer_names": [["wood_body"], ["outline"]], "preview_mode": "both"},
            {"frame_index": 1, "backgrounds": ["mc_hud", "mc_slot", "checker"],
             "show_grid": True, "grid_mode": "none", "save_preview_to": "D:/art/preview.png"},
            {"frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"],
             "grid_mode": "none", "preview_scale": "auto", "thumbnail_sizes": ["native", 32]},
            {"frame_index": 1, "preview_scale": "auto", "diagnostic_views": ["silhouette", "grayscale"],
             "tile_preview": True},
        ),
    ),
    ToolSpec(
        "review", "review_contact_sheet", "core", Stage.REVIEW,
        resources=locks.lock_contact_sheet,
        exclusive_arguments=(CONTACT_SHEET_SOURCE, CONTACT_SHEET_FILE_PATHS),
        terms=(
            "拼图", "横排", "并排", "套装对比", "多图对比", "参考图", "多帧对比",
            "contact sheet", "side by side", "compare", "hud", "reference", "png",
        ),
        examples=(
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
    # transform
    ToolSpec(
        "transform", "flip_layer", "extension", Stage.EDIT,
        terms=('翻转图层', 'flip layer'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "transform", "rotate_layer", "extension", Stage.EDIT,
        terms=('旋转图层', 'rotate layer'),
        examples=({'layer_name': 'ink', 'frame_index': 1},),
    ),
    ToolSpec(
        "transform", "resize_canvas", "extension", Stage.EDIT,
        terms=('调整画布', 'resize canvas'),
        examples=({'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "transform", "crop_canvas", "extension", Stage.EDIT,
        terms=('裁剪画布', 'crop canvas'),
        examples=({'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    # layers
    ToolSpec("layers", "delete_layer", "core", Stage.EDIT),
    ToolSpec("layers", "rename_layer", "core", Stage.EDIT),
    ToolSpec(
        "layers", "duplicate_layer", "extension", Stage.EDIT,
        terms=("同文件复制图层", "duplicate layer"),
        examples=({'layer_name': 'ink'},),
    ),
    ToolSpec(
        "layers", "reorder_layer", "extension", Stage.EDIT,
        terms=('调整图层顺序', 'layer order'),
        examples=({'layer_name': 'ink', 'position': 2},),
    ),
    ToolSpec(
        "layers", "set_layer_blend_mode", "extension", Stage.EDIT,
        terms=('混合模式', 'blend mode'),
        examples=({'layer_name': 'ink', 'mode': 'multiply'},),
    ),
    ToolSpec(
        "layers", "merge_layer_down", "extension", Stage.EDIT,
        terms=('向下合并', 'merge down'),
        examples=({'layer_name': 'ink'},),
    ),
    ToolSpec(
        "layers", "flatten_sprite", "extension", Stage.EDIT,
        terms=('合并图层', 'flatten sprite'),
        examples=({},),
    ),
    # selection
    ToolSpec(
        "selection", "move_region", "extension", Stage.EDIT,
        terms=('移动区域', 'move region'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'dest_x': 6, 'dest_y': 6},
        ),
    ),
    ToolSpec(
        "selection", "copy_region", "extension", Stage.EDIT,
        terms=('复制区域', 'copy region'),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'dest_x': 6, 'dest_y': 6},
        ),
    ),
    ToolSpec(
        "selection", "erase_region", "extension", Stage.EDIT,
        terms=('擦除区域', 'erase region'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'x': 0, 'y': 0, 'width': 8, 'height': 8},),
    ),
    ToolSpec(
        "selection", "erase_color", "extension", Stage.EDIT,
        terms=('擦除颜色', 'erase color'),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'color': '#123456'},),
    ),
    # fx
    ToolSpec(
        "fx", "replace_color", "extension", Stage.EDIT,
        terms=("换色", "替换颜色", "recolor"),
        examples=(
            {'layer_name': 'ink', 'frame_index': 1, 'from_color': '#123456', 'to_color': '#654321'},
        ),
    ),
    ToolSpec(
        "fx", "draw_dither_detail", "extension", Stage.EDIT,
        terms=("抖动", "纹理", "质感", "噪点", "bayer"),
        examples=({
        "layer_name": "body", "frame_index": 1, "x": 4, "y": 4,
        "width": 8, "height": 8, "color": "#F2C48D", "density": 0.5,
    },),
    ),
    # analysis
    ToolSpec(
        "analysis", "render_onion_skin", "extension", Stage.REVIEW,
        resources=locks.lock_onion_skin,
        role="terminal",
        terms=("洋葱皮", "残影", "动画连续性", "onion"),
        examples=({'frame_index': 2, 'scale': 4}, {'frame_index': 2, 'output_filename': 'onion.png'}),
    ),
    ToolSpec(
        "analysis", "compare_frames", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("帧差异", "对比帧", "diff"),
        examples=({'frame_a': 1, 'frame_b': 2},),
    ),
    ToolSpec(
        "analysis", "get_color_stats", "core", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("实际用色", "颜色统计", "参考图", "reference", "png"),
        examples=({"filename": "D:/art/vanilla_potion.png", "top": 16},),
    ),
    # script
    ToolSpec(
        "script", "run_lua_script", "core", Stage.ESCAPE_HATCH,
        resources=locks.lock_edit_review,
        examples=({
        "script": "local s = app.activeSprite\nlocal layer = s.layers[1]\nlocal cel = layer:cel(1) or s:newCel(layer, 1, Image(1, 1, s.colorMode), Point(0, 0))\ncel.image:putPixel(0, 0, app.pixelColor.rgba(255, 255, 255, 255))",
        "auto_save": True, "review": {"frame_index": 1, "preview_scale": "auto"},
    },),
    ),
    # native_fx
    ToolSpec(
        "native_fx", "extract_palette", "core", Stage.INSPECT,
        resources=locks.lock_palette_extraction,
        role="inspect",
        terms=("提取色板", "量化色板", "参考图", "reference", "png"),
        examples=({"filename": "D:/art/vanilla_potion.png", "max_colors": 16},),
    ),
    # sprite_map
    ToolSpec(
        "sprite_map", "create_layered_sprite", "extension", Stage.INIT,
        resources=locks.lock_create,
        terms=("复合网格", "分层绘制", "分层创建", "拆分层", "layered sprite"),
        examples=({
        "filename": "D:/art/coin.aseprite",
        "rows": [".SS.", "SBB.", ".OO."],
        "palette": {"B": "#8B5A2B", "S": "#F2C48D", "O": "#2A1810"},
        "layers": [
            {"name": "base", "mapping": {"B": "B", "S": "B"}},
            {"name": "shine", "mapping": {"S": "S"}},
            {"name": "outline", "mapping": {"O": "O"}},
        ],
        "sync_palette": True,
    },),
    ),
    # export
    ToolSpec(
        "export", "export_atlas", "extension", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        terms=("命名切片", "图集导出", "UV 清单", "atlas", "manifest"),
        examples=({"output_filename": "atlas.png", "data_filename": "atlas.json", "slice_names": ["button"]},),
    ),
    ToolSpec(
        "export", "export_spritesheet", "extension", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        terms=("精灵表", "图集导出", "spritesheet", "atlas"),
        examples=({"output_filename": "D:/art/sheet.png", "sheet_type": "horizontal", "scale": 1},),
    ),
    ToolSpec(
        "export", "export_layers", "extension", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        terms=("分图层导出", "导出图层", "split layers"),
        examples=({"output_directory": "D:/art/layers"},),
    ),
    ToolSpec(
        "export", "export_group_sprites", "extension", Stage.EXPORT,
        resources=locks.lock_group_sprite_export,
        role="terminal",
        terms=("隔离导出", "分组散图", "group sprite export"),
        examples=({"container_group": ["icons"], "targets": [{"layer_name": "button", "output_filename": "button.png"}]},),
    ),
    ToolSpec(
        "export", "export_animation_gifs", "extension", Stage.EXPORT,
        resources=locks.lock_animation_gif_export,
        role="terminal",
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
        "export", "inspect_gif", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("GIF 元数据", "inspect gif frames", "gif frame duration"),
        examples=({"filename": "hero.gif"},),
    ),
    ToolSpec(
        "export", "export_slices_to_minecraft", "extension", Stage.EXPORT,
        resources=locks.lock_export,
        role="terminal",
        terms=("切片导出", "套装纹理", "批量导出", "minecraft", "slice"),
        examples=({
        "filename": "D:/art/armor.aseprite",
        "output_directory": "D:/art/textures/item",
        "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"],
    },),
    ),
    ToolSpec(
        "export", "export_minecraft_gui_sprites", "extension", Stage.EXPORT,
        resources=locks.lock_gui_sprite_export,
        role="terminal",
        terms=("原版 GUI", "九宫格导出", "gui.scaling", "gui sprites", "nine slice"),
        examples=({
            "output_directory": "assets/minecraft/textures/gui/sprites",
            "targets": [{"slice_name": "BUTTON", "resource_path": "widget/button"}],
        },),
    ),
    # animation
    ToolSpec(
        "animation", "tween_cel_positions", "extension", Stage.EDIT,
        terms=("补间", "位移补间", "tween"),
        examples=(
            {"layer_name": "ink", "start_frame": 1, "end_frame": 4, "start_x": 0, "start_y": 0, "end_x": 3, "end_y": 0},
        ),
    ),
    ToolSpec(
        "animation", "offset_cel_positions", "extension", Stage.EDIT,
        terms=("批量偏移", "整体移动", "nudge", "offset"),
        exclusive_arguments=(OFFSET_LAYER_SELECTION,),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'dx': 2, 'dy': -1},
            {'layer_names': [["calico", "head"], ["tabby", "head"]], 'start_frame': 4, 'end_frame': 5, 'dx': 0, 'dy': 1},
        ),
    ),
    ToolSpec(
        "animation", "tween_cel_positions_eased", "extension", Stage.EDIT,
        terms=("缓动补间", "平滑移动", "easing", "tween"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_x': 0, 'start_y': 0, 'end_x': 4, 'end_y': 0},
        ),
    ),
    ToolSpec(
        "animation", "oscillate_cel_positions", "extension", Stage.EDIT,
        terms=("呼吸动画", "漂浮", "正弦摆动", "bob", "float", "oscillate"),
        examples=({'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4},),
    ),
    ToolSpec(
        "animation", "tween_cel_opacity_eased", "extension", Stage.EDIT,
        terms=("淡入淡出", "透明度补间", "fade", "opacity"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_opacity': 255, 'end_opacity': 64},
        ),
    ),
    ToolSpec(
        "animation", "tween_cel_scale_eased", "extension", Stage.EDIT,
        terms=("缩放补间", "伸缩动画", "scale", "tween"),
        examples=(
            {'layer_name': 'ink', 'start_frame': 1, 'end_frame': 4, 'start_scale': 1.0, 'end_scale': 2.0},
        ),
    ),
    # preview
    ToolSpec(
        "preview", "start_preview_server", "extension", Stage.UTILITY,
        resources=locks.lock_preview_service,
        terms=("网页预览", "本地预览", "http", "preview server"),
        examples=({'port': 8000},),
    ),
    ToolSpec(
        "preview", "stop_preview_server", "extension", Stage.UTILITY,
        resources=locks.lock_preview_service,
        role="terminal",
        terms=("停止预览", "preview server"),
        examples=({'port': 8000},),
    ),
    # scene
    ToolSpec(
        "scene", "copy_layers_between_sprites", "extension", Stage.EDIT,
        resources=locks.lock_layer_copy,
        terms=(
            "跨文件", "复制图层", "复用图层", "同步图层",
            "copy layer", "between files", "cross sprite",
        ),
            examples=({
            "source_filename": "D:/art/potion.aseprite",
            "target_filename": "D:/art/splash_potion.aseprite",
            "layer_names": [["bottle_back"], ["bottle_front"]],
        },),
    ),
    # quality
    ToolSpec(
        "quality", "ensure_layers_present", "extension", Stage.EDIT,
        terms=("补齐帧", "补齐cel", "质量检查", "fill missing cels"),
        examples=({"layer_names": ["ink"], "start_frame": 1},),
    ),
    ToolSpec(
        "quality", "inspect_pixel_quality", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("像素体检", "半透明", "杂点", "外轮廓", "接缝", "对称", "pixel quality", "seam", "symmetry"),
        examples=({"frame_index": 1}, {"checks": ["seams", "symmetry"],
                    "symmetry_axis": {"orientation": "vertical", "coordinate": 7.5}}),
    ),
    ToolSpec(
        "quality", "clean_isolated_pixels", "extension", Stage.EDIT,
        terms=("孤立像素", "杂点清理", "clean isolated pixels", "speckle"),
        examples=({"layer_name": ["ink"], "frame_index": 1, "region": {"x": 1, "y": 1, "width": 8, "height": 8}},),
    ),
    ToolSpec(
        "quality", "validate_scene", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("场景校验", "检查缺失图层", "质量检查", "qa"),
        examples=({"required_layers": ["ink"], "start_frame": 1},),
    ),
    ToolSpec(
        "quality", "audit_animation", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("动画审计", "重叠检查", "质量检查", "audit"),
        examples=(
            {"layer_frame_ranges": [{"layer": ["art", "ink"], "ranges": [[1, 4]]}], "report_cels": True},
        ),
    ),
    ToolSpec(
        "quality", "animation_sanitize", "extension", Stage.EDIT,
        terms=("动画修复", "清理帧", "图层重排", "sanitize"),
        examples=({'report_only': True},),
    ),
    # drawing
    ToolSpec(
        "drawing", "draw_geometry", "extension", Stage.DRAW,
        terms=("批量绘图", "几何绘制", "多边形路径", "batch geometry", "batch drawing"),
        examples=({"frame_index": 1, "operations": [
        {"kind": "polygon", "layer_name": "quill", "fill": True, "color": "#65726A",
         "points": [{"x": 39, "y": 36}, {"x": 58, "y": 17}, {"x": 59, "y": 22}, {"x": 49, "y": 33}]},
        {"kind": "path", "layer_name": "quill", "color": "#D2AB64",
         "points": [{"x": 38, "y": 39}, {"x": 45, "y": 33}, {"x": 55, "y": 22}]},
    ]},),
    ),
    ToolSpec(
        "drawing", "draw_bevel_panel", "extension", Stage.DRAW,
        terms=("UI面板", "斜角", "物品槽", "窗体框架", "按钮面板", "gui", "panel", "bevel", "mc_slot", "mc_panel"),
        examples=(
            {"layer_name": "slots", "frame_index": 1, "x": 7, "y": 7, "width": 18, "height": 18, "preset": "mc_slot"},
            {"layer_name": "window", "frame_index": 1, "x": 0, "y": 0, "width": 64, "height": 48, "preset": "mc_panel"},
        ),
    ),
    ToolSpec(
        "drawing", "draw_nine_slice_panel", "extension", Stage.DRAW,
        resources=locks.lock_panel,
        terms=("九宫格", "九宫格绘制", "拉伸面板", "UI面板", "9-slice", "9-patch", "panel", "gui"),
        examples=(
            {
                "layer_name": "dialog", "frame_index": 1, "x": 4, "y": 4, "width": 48, "height": 28,
                "slice_name": "panel", "source_filename": "D:/art/ui_template.aseprite", "fill_mode": "tile",
            },
        ),
    ),
    # fx
    ToolSpec(
        "fx", "outline_cel", "extension", Stage.EDIT,
        terms=("描边", "轮廓", "外框", "outline", "border", "stroke"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "color": "#1E1428", "include_diagonals": False},
        ),
    ),
    ToolSpec(
        "fx", "drop_shadow", "extension", Stage.EDIT,
        terms=("投影", "落影", "阴影", "drop shadow", "cast shadow", "clipped shadow"),
        examples=({"layer_name": "quill_pen", "frame_index": 1, "shadow_layer": "quill_shadow",
                     "dx": 1, "dy": 3, "color": "#231A1480", "clip_to_layer": "frame_base"},),
    ),
    ToolSpec(
        "fx", "adjust_hsl", "extension", Stage.EDIT,
        terms=("色相", "色相偏移", "色相调整", "饱和度", "调色", "hue", "saturation", "hsl"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "hue_shift": -15, "saturation_shift": 10, "lightness_shift": 8},
        ),
    ),
    ToolSpec(
        "fx", "apply_dither_gradient", "extension", Stage.DRAW,
        terms=("抖动", "渐变", "过渡", "bayer", "gradient"),
        examples=({
        "layer_name": "base", "frame_index": 1, "x": 0, "y": 0,
        "width": 16, "height": 16, "color_start": "#306082", "color_end": "#5FCDE4", "horizontal": False,
    },),
    ),
    ToolSpec(
        "fx", "apply_dither_pattern", "extension", Stage.DRAW,
        terms=("抖动", "纹理", "质感", "棋盘格", "bayer", "pattern"),
        examples=({
        "layer_name": "base", "frame_index": 1, "x": 2, "y": 2,
        "width": 12, "height": 12, "color_a": "#5B6EE1", "color_b": "#639BFF", "density": 0.5,
    },),
    ),
    # slices
    ToolSpec(
        "slices", "create_group_slices", "extension", Stage.EDIT,
        terms=("分组切片", "生成切片", "create slices from group"),
        examples=({"container_group": ["icons"], "targets": [{"layer_name": "button", "slice_name": "BUTTON"}]},),
    ),
    ToolSpec(
        "slices", "create_slice", "extension", Stage.EDIT,
        terms=("切片", "命名切片", "九宫格", "slice", "9-slice"),
        examples=({"name": "cat_helmet", "x": 0, "y": 0, "width": 16, "height": 16},),
    ),
    ToolSpec(
        "slices", "set_slice_center", "extension", Stage.EDIT,
        terms=("九宫格", "切片中心", "9-slice", "9-patch"),
        examples=({"name": "panel", "x": 1, "y": 1, "width": 6, "height": 6},),
    ),
    ToolSpec(
        "slices", "set_slice_pivot", "extension", Stage.EDIT,
        terms=("锚点", "轴心", "pivot"),
        examples=({'name': 'panel', 'x': 4, 'y': 4},),
    ),
    ToolSpec(
        "slices", "list_slices", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        terms=("查看切片", "切片列表", "slice"),
        examples=({},),
    ),
    ToolSpec(
        "slices", "delete_slice", "extension", Stage.EDIT,
        terms=("删除切片", "slice"),
        examples=({'name': 'panel'},),
    ),
    # tilemap
    ToolSpec(
        "tilemap", "create_tilemap_layer", "extension", Stage.EDIT,
        terms=("瓦片", "瓦片图", "tilemap", "tileset"),
        examples=({'layer_name': 'tiles', 'tile_width': 8, 'tile_height': 8},),
    ),
    ToolSpec(
        "tilemap", "draw_on_tile", "extension", Stage.DRAW,
        terms=("绘制瓦片", "tilemap"),
        examples=(
            {"layer_name": "tiles", "tile_index": 1, "pixels": [{"x": 0, "y": 0, "color": "#FFFFFF"}]},
        ),
    ),
    ToolSpec(
        "tilemap", "set_tiles", "extension", Stage.EDIT,
        terms=("铺设瓦片", "tilemap"),
        examples=(
            {'layer_name': 'tiles', 'frame_index': 1, 'tiles': [{'col': 0, 'row': 0, 'tile_index': 0}]},
        ),
    ),
    ToolSpec(
        "tilemap", "get_tile_at", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        examples=({"layer_name": "tiles", "frame_index": 1, "col": 0, "row": 0},),
        terms=('瓦片', '瓦片索引', 'tile index'),
    ),
    ToolSpec(
        "tilemap", "get_tilemap_info", "extension", Stage.INSPECT,
        resources=locks.lock_read,
        role="inspect",
        examples=({"layer_name": "tiles"},),
        terms=('瓦片', '瓦片图信息', 'tilemap info'),
    ),
    # text
    ToolSpec(
        "text", "list_text_fonts", "extension", Stage.UTILITY,
        resources=locks.lockless,
        terms=("字体列表", "可用字体", "font"),
        examples=({},),
    ),
    ToolSpec(
        "text", "measure_text", "extension", Stage.UTILITY,
        resources=locks.lockless,
        terms=("测量文字", "字体尺寸", "text"),
        examples=({'text': 'Play', 'font': 'DejaVu Sans'},),
    ),
    ToolSpec(
        "text", "draw_text", "extension", Stage.DRAW,
        terms=("文字", "写字", "像素字", "文本", "text", "font"),
        examples=(
            {"text": "A", "font": "DejaVu Sans", "x": 0, "y": 0, "layer_name": "label", "frame_index": 1},
        ),
    ),
    # native_fx
    ToolSpec(
        "native_fx", "outline_native", "extension", Stage.EDIT,
        terms=("描边", "轮廓", "外框", "加边", "outline", "border", "stroke", "silhouette"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "color": "#1E1428", "place": "outside", "matrix": "circle"},
        ),
    ),
    ToolSpec(
        "native_fx", "adjust_hsl_native", "extension", Stage.EDIT,
        terms=("色相", "饱和度", "调色", "明度", "hue", "saturation", "hsl"),
        examples=(
            {"layer_name": "body", "frame_index": 1, "hue": 15, "saturation": 10, "lightness": 12},
        ),
    ),
    ToolSpec(
        "native_fx", "adjust_brightness_contrast", "extension", Stage.EDIT,
        terms=("亮度", "对比度", "明暗", "提亮", "变暗", "brightness", "contrast", "darken", "lighten"),
        examples=({"layer_name": "body", "frame_index": 1, "brightness": 15, "contrast": 10},),
    ),
    ToolSpec(
        "native_fx", "invert_colors", "extension", Stage.EDIT,
        terms=("反色", "负片", "invert"),
        examples=({'layer_name': 'ink', 'frame_index': 1, 'width': 4, 'height': 4},),
    ),
    ToolSpec(
        "native_fx", "apply_convolution", "extension", Stage.EDIT,
        terms=("模糊", "锐化", "浮雕", "边缘检测", "滤镜", "卷积", "blur", "sharpen", "emboss", "filter"),
        examples=({"layer_name": "fx", "frame_index": 1, "matrix": "sharpen-3x3"},),
    ),
    ToolSpec(
        "native_fx", "list_convolution_matrices", "extension", Stage.UTILITY,
        resources=locks.lockless,
        terms=("滤镜列表", "卷积矩阵", "blur", "sharpen"),
        examples=({},),
    ),
)
TOOL_CATALOG = MappingProxyType({tool.name: tool for tool in _TOOLS})
if len(TOOL_CATALOG) != len(_TOOLS):
    raise ValueError("Duplicate names in the tool catalog")
