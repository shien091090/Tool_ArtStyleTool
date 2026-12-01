"""組出送 GPT Image 2 的英文指令(骨架見規格附錄, 加上實驗後補的背景、斜角小角色、參考圖句、鏡頭與像素句)。"""
from .geometry import canvas_size, frame_rect, object_bbox, scale, to_screen
from .presets import DEFAULT_BOX_COLOR, TERRAINS

ASSET_REFS_MAX = 4

CAMERA_SENTENCE = {
    "xfar": "The camera is very far away: every character and object is small. "
            "Keep all of them clearly visible at their small size.",
    "far": "The camera is far away: characters and objects are fairly small.",
    "std": None,
    "near": "The camera is close: characters and objects are large and detailed.",
    "xnear": "This is a close-up view: characters and objects are very large and highly detailed.",
}


def position_word(bbox, w: float, h: float) -> str:
    """外框中心落在畫面九宮格的哪一格。"""
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    v = ("top", "middle", "bottom")[min(2, int(cy / h * 3))]
    hz = ("left", "center", "right")[min(2, int(cx / w * 3))]
    return "center" if (v, hz) == ("middle", "center") else f"{v}-{hz}"


def _style_phrase(scene: dict, has_assets: bool) -> str | None:
    st = scene["style"]
    if st["text"].strip():
        return st["text"].strip()
    if st["refs"]:
        return "the art style of the reference images"
    if has_assets:
        return "the same style as the finished elements"
    return None


def _terrains(scene: dict) -> list[dict]:
    g = scene.get("ground")
    if not g:
        return []
    used = {c for c in g["cells"] if c}
    return [t for t in TERRAINS + g.get("custom", []) if t["label"] in used]


def _screen_bbox(view: str, pixel: bool, camera: str, obj: dict):
    x0, y0, x1, y1 = object_bbox(view, obj, pixel)
    return (*to_screen(view, pixel, camera, x0, y0), *to_screen(view, pixel, camera, x1, y1))


def _pixel_sentence(view: str, camera: str) -> str:
    w, h = canvas_size(view)
    s = int(scale(True, camera))
    line = (f"This is a pixel art game with a native resolution of {w // s}×{h // s}; every game pixel is shown "
            f"as a {s}×{s} square. Draw everything — characters, objects, background and ground — as crisp pixel "
            f"art with the same {s}×{s} pixel size, hard edges, no anti-aliasing, no blur and a limited palette.")
    if view == "topdown":
        line += " Ground tiles are 16×16 game pixels."
    elif view == "iso":
        line += " Ground tiles are 32×16 game pixel diamonds."
    return line


def _visible(scene: dict):
    view, pixel, camera = scene["view"], scene.get("pixel", False), scene.get("camera", "std")
    fx0, fy0, fx1, fy1 = frame_rect(view, pixel, camera)

    def in_frame(o):
        x0, y0, x1, y1 = object_bbox(view, o, pixel)
        return min(x1, fx1) > max(x0, fx0) and min(y1, fy1) > max(y0, fy0)
    return [o for o in scene["objects"] if in_frame(o)]


def asset_refs(scene: dict) -> list[dict]:
    """畫面內的素材, 同一張圖只留一個, 最多 ASSET_REFS_MAX 張(依序附在參考圖最前面)。"""
    seen, out = set(), []
    for o in _visible(scene):
        if o["kind"] == "asset" and o["asset"] not in seen:
            seen.add(o["asset"])
            out.append(o)
    return out[:ASSET_REFS_MAX]


def build_prompt(scene: dict) -> str:
    view = scene["view"]
    pixel, camera = scene.get("pixel", False), scene.get("camera", "std")
    w, h = canvas_size(view)
    game = " ".join(["2D", scene["style"]["genre"].strip(), "game"]).replace("  ", " ")
    assets = asset_refs(scene)
    boxes = [o for o in _visible(scene) if o["kind"] != "asset"]
    style = _style_phrase(scene, bool(assets))

    lines = []
    if assets:
        # 素材已從灰盒圖挖掉, 改成附圖給 AI 看畫風; 畫完程式貼回, AI 不可以自己畫
        names = ", ".join(f'"{a["name"]}"' for a in assets)
        lines.append(f"This is a greybox layout mockup of a {game} screen. Repaint it as a polished, finished "
                     "in-game screenshot.")
        n = len(assets)
        lines.append(f"The first {n} additional image{'s' if n > 1 else ''} show{'' if n > 1 else 's'} finished "
                     f"art of {names}. They will be pasted into the scene afterwards at their own positions, so do "
                     "NOT draw them or any copy of them anywhere in the scene; just paint the background and ground "
                     "naturally where they will stand.")
        draw_in = f"drawn in exactly {style}" if style.startswith("the ") else f"drawn in exactly the same {style} style"
        lines.append("Every flat grey/colored labeled block is a placeholder for the object named in its label: "
                     f"replace each with a real, detailed version of that object {draw_in}, matching the palette, "
                     "outline and level of detail of the finished elements, so the whole screen looks like one "
                     "consistent game.")
    else:
        lines.append(f"This is a greybox layout mockup of a {game} screen. "
                     + (f"Repaint it as a polished, finished in-game screenshot in {style}"
                        + ("" if style.startswith("the ") else " style") + "." if style
                        else "Repaint it as a polished, finished in-game screenshot."))
        lines.append("Each block is a placeholder for the object named in its label: replace it with a real, "
                     "detailed version of that object.")
    lines.append("Keep the exact composition, camera angle, and the position and size of every element.")
    if pixel:
        lines.append(_pixel_sentence(view, camera))
    elif CAMERA_SENTENCE[camera]:
        lines.append(CAMERA_SENTENCE[camera])
    if boxes:
        lines.append("Placeholders:")
        for o in boxes:
            color = "grey" if o["color"].lower() == DEFAULT_BOX_COLOR else o["color"]
            lines.append(f'- "{o["label"]}" ({color} block, {position_word(_screen_bbox(view, pixel, camera, o), w, h)})')
    terrains = _terrains(scene)
    if terrains:
        tiles = ", ".join(f'"{t["label"]}" ({t["color"]})' for t in terrains)
        lines.append(f"Ground tiles: {tiles}.")
    bg = scene["background"]
    if bg.get("plain"):
        lines.append(f"The background must stay a completely plain, flat, solid {bg['color']} color with nothing "
                     "drawn on it: no sky, clouds, scenery, mountains, buildings, gradient or decoration. Only draw "
                     "the placeholder objects on top of it.")
        if terrains:
            lines.append("The ground tiles are placeholders: paint them fully as finished art.")
    else:
        lines.append(f"The flat {bg['label']} background and any ground tiles are placeholders too: paint them "
                     "fully as finished art, never leave them flat.")
    if view == "iso":
        lines.append("Small characters are tall thin blocks: keep every small character clearly visible at its position.")
    if scene["style"]["refs"]:
        lines.append(f"The {'remaining ' if assets else ''}additional images are style references only: "
                     "match their art style, palette and rendering, not their content.")
    lines.append("Do not draw any label text, UI or HUD.")
    return "\n".join(lines)
