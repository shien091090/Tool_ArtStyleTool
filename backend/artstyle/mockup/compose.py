"""AI 結果的後處理: 對齊畫布、貼回素材; 候選圖框選去背; 找框到的灰盒。"""
import math

import cv2
import numpy as np

from .geometry import object_bbox, to_screen

RATIO_TOLERANCE = 0.02
EMPTY_CUT = "框內找不到物件, 換個框"
# 框選去背用專門去背模型; SAM 3 依框切會把背景(雲、草)一起包進來
RMBG_MODEL = "fal-ai/birefnet/v2"


def fit_to_canvas(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """比例差超過 2% 先置中裁成畫布比例, 再縮放到畫布尺寸; 回傳 RGB。"""
    if img.ndim == 2:
        img = np.repeat(img[..., None], 3, axis=2)
    img = img[..., :3]
    ih, iw = img.shape[:2]
    target = w / h
    if abs((iw / ih) / target - 1) > RATIO_TOLERANCE:
        if iw / ih > target:
            nw = round(ih * target)
            x0 = (iw - nw) // 2
            img = img[:, x0:x0 + nw]
        else:
            nh = round(iw / target)
            y0 = (ih - nh) // 2
            img = img[y0:y0 + nh]
    if img.shape[:2] == (h, w):
        return np.ascontiguousarray(img)
    shrink = img.shape[1] > w
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_CUBIC)


def paste_layer(img: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """素材層(RGBA, 同尺寸)不透明處(alpha > 127)蓋回結果圖。"""
    out = img[..., :3].copy()
    keep = layer[..., 3] > 127
    out[keep] = layer[..., :3][keep]
    return out


def dig_out(grey: np.ndarray, layer: np.ndarray, pad: int = 6) -> np.ndarray:
    """送 AI 前把素材位置挖掉(外擴 pad 補周圍): AI 看不到素材就不會自己重畫一份, 貼回時才不會重影。"""
    rgb = np.ascontiguousarray(grey[..., :3])
    mask = np.where(layer[..., 3] > 0, 255, 0).astype(np.uint8)
    if not mask.any():
        return rgb
    mask = cv2.dilate(mask, np.ones((2 * pad + 1, 2 * pad + 1), np.uint8))
    return cv2.inpaint(rgb, mask, 5, cv2.INPAINT_TELEA)


def on_white(rgba: np.ndarray) -> np.ndarray:
    """透明素材疊白底(給 AI 當參考圖)。"""
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        return rgba[..., :3]
    a = rgba[..., 3:].astype(np.float32) / 255
    return (rgba[..., :3] * a + 255 * (1 - a)).astype(np.uint8)


def snap_mask(alpha: np.ndarray, grid: int) -> np.ndarray:
    """遮罩對齊 grid×grid 方塊: 方塊內過半是前景就整塊前景(尺寸要能整除)。"""
    h, w = alpha.shape
    fg = (alpha > 0).reshape(h // grid, grid, w // grid, grid).sum(axis=(1, 3)) * 2 > grid * grid
    return np.repeat(np.repeat(np.where(fg, 255, 0).astype(np.uint8), grid, axis=0), grid, axis=1)


def cut_object(client, img: np.ndarray, box, grid: int = 1) -> np.ndarray:
    """框內裁出來交給去背模型(BiRefNet), 只留主體, 裁到不透明範圍(RGBA)。
    grid > 1(像素場景): 遮罩對齊方塊, 裁切對齊方塊邊界, 再每 grid 取一點縮回原生解析度。"""
    h, w = img.shape[:2]
    x0, y0 = max(0, math.floor(box[0])), max(0, math.floor(box[1]))
    x1, y1 = min(w, math.ceil(box[2])), min(h, math.ceil(box[3]))
    if x1 - x0 < 2 or y1 - y0 < 2:
        raise ValueError(EMPTY_CUT)
    rgb = np.ascontiguousarray(img[..., :3])
    out = client.run_image(RMBG_MODEL, np.ascontiguousarray(rgb[y0:y1, x0:x1]), output_format="png")
    if out.ndim != 3 or out.shape[2] != 4:
        raise ValueError("去背結果沒有透明通道, 再試一次")
    a = out[..., 3]
    if a.shape != (y1 - y0, x1 - x0):
        a = cv2.resize(a, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
    alpha = np.zeros((h, w), np.uint8)
    alpha[y0:y1, x0:x1] = np.where(a > 127, 255, 0)
    if grid > 1:
        alpha = snap_mask(alpha, grid)
    ys, xs = np.nonzero(alpha)
    if not len(ys):
        raise ValueError(EMPTY_CUT)
    rgba = np.dstack([rgb, alpha])
    if grid > 1:
        top, left = ys.min(), xs.min()  # 對齊後前景邊界一定落在方塊邊上
        return rgba[top:ys.max() + 1:grid, left:xs.max() + 1:grid]
    return rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def overlap_suggest(objects: list[dict], view: str, box, pixel: bool = False, camera: str = "std") -> dict | None:
    """和框(輸出像素)重疊面積最大的灰盒(不看素材); 物件依候選當時的鏡頭換算; 都沒重疊回 None。"""
    best, area = None, 0.0
    for o in objects:
        if o["kind"] == "asset":
            continue
        x0, y0, x1, y1 = object_bbox(view, o, pixel)
        bx0, by0 = to_screen(view, pixel, camera, x0, y0)
        bx1, by1 = to_screen(view, pixel, camera, x1, y1)
        a = max(0.0, min(bx1, box[2]) - max(bx0, box[0])) * max(0.0, min(by1, box[3]) - max(by0, box[1]))
        if a > area:
            best, area = o, a
    return best
