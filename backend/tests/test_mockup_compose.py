import numpy as np
import pytest

from artstyle.mockup.compose import cut_object, fit_to_canvas, overlap_suggest, paste_layer


class FakeRmbg:
    """去背模型: 回傳和裁切同尺寸的 RGBA, alpha 由 mask(整張圖座標)裁出; mask=None 回 RGB"""
    def __init__(self, mask):
        self.mask = mask
        self.calls = []

    def run_image(self, model, img, **params):
        self.calls.append((model, img.shape, params))
        if self.mask is None:
            return img.copy()
        y0, x0 = self.origin
        a = self.mask[y0:y0 + img.shape[0], x0:x0 + img.shape[1]]
        return np.dstack([img, a])


def _cut(mask, img, box, grid=1):
    f = FakeRmbg(mask)
    f.origin = (max(0, int(box[1])), max(0, int(box[0])))
    return cut_object(f, img, box, grid), f


def test_fit_same_ratio():
    img = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), np.uint8)
    out = fit_to_canvas(img, 1280, 720)
    assert out.shape == (720, 1280, 3) and (out == img).all()


def test_fit_crops_ratio():
    img = np.zeros((1536, 1024, 3), np.uint8)
    img[:] = (0, 200, 0)
    img[:, :80] = (200, 0, 0)
    img[:, 944:] = (0, 0, 200)
    out = fit_to_canvas(img, 720, 1280)
    assert out.shape == (1280, 720, 3)
    assert abs(int(out[640, 2, 1]) - 200) < 10 and out[640, 2, 0] < 10 and out[640, 717, 2] < 10


def test_fit_drops_alpha():
    assert fit_to_canvas(np.zeros((72, 128, 4), np.uint8), 128, 72).shape == (72, 128, 3)


def test_paste_layer():
    img = np.zeros((4, 4, 3), np.uint8)
    layer = np.zeros((4, 4, 4), np.uint8)
    layer[0, 0] = (255, 0, 0, 200)
    layer[1, 1] = (0, 255, 0, 50)
    out = paste_layer(img, layer)
    assert out[0, 0].tolist() == [255, 0, 0] and out[1, 1].tolist() == [0, 0, 0]


def _mask(y0, y1, x0, x1, shape=(100, 100)):
    m = np.zeros(shape, np.uint8)
    m[y0:y1, x0:x1] = 255
    return m


def test_cut_crops_box_and_keeps_subject():
    img = np.full((100, 100, 3), 50, np.uint8)
    out, f = _cut(_mask(20, 40, 25, 35), img, [10, 10, 50, 50])
    assert out.shape == (20, 10, 4) and (out[..., 3] == 255).all()
    assert f.calls[0][0] == "fal-ai/birefnet/v2" and f.calls[0][1] == (40, 40, 3)


def test_cut_mask_spilling_outside_is_clipped():
    img = np.full((100, 100, 3), 50, np.uint8)
    out, _ = _cut(_mask(0, 100, 0, 100), img, [10, 10, 30, 40])
    assert out.shape == (30, 20, 4)


def test_cut_empty():
    img = np.full((100, 100, 3), 50, np.uint8)
    with pytest.raises(ValueError, match="框內找不到物件"):
        _cut(_mask(70, 95, 70, 95), img, [10, 10, 50, 50])
    with pytest.raises(ValueError, match="透明通道"):
        _cut(None, img, [10, 10, 50, 50])


def test_cut_clamps_box():
    img = np.full((100, 100, 3), 50, np.uint8)
    _, f = _cut(_mask(0, 20, 0, 20), img, [-50, -50, 30, 30])
    assert f.calls[0][1] == (30, 30, 3)
    with pytest.raises(ValueError, match="框內找不到物件"):
        _cut(_mask(0, 20, 0, 20), img, [200, 200, 300, 300])


def test_overlap_suggest():
    a = {"id": "o1", "kind": "box", "label": "樹", "x": 0, "y": 0, "w": 100, "h": 100}
    b = {"id": "o2", "kind": "box", "label": "主角", "x": 100, "y": 0, "w": 100, "h": 100}
    asset = {"id": "o3", "kind": "asset", "x": 400, "y": 0, "w": 100, "h": 100}
    assert overlap_suggest([a, b, asset], "side", [80, 0, 180, 50])["id"] == "o2"
    assert overlap_suggest([a, b, asset], "side", [410, 10, 450, 50]) is None


def test_cut_grid_native_size():
    img = np.full((100, 100, 3), 50, np.uint8)
    img[::4, ::4] = 50
    m = np.zeros((100, 100), np.uint8)
    m[10:31, 13:42] = 255  # 邊緣切在 4×4 方塊中間
    out, _ = _cut(m, img, [0, 0, 100, 100], grid=4)
    assert out.shape[2] == 4 and set(np.unique(out[..., 3])) <= {0, 255}
    # 方塊內過半才算前景: 列方塊 3~7(12~31)、行方塊 3~9(12~39), 縮回原生解析度
    assert out.shape[:2] == (5, 7)


def test_overlap_with_camera():
    far = {"id": "o1", "kind": "box", "label": "遠方", "x": 1700, "y": 400, "w": 100, "h": 100}
    box = [1170, 380, 1220, 430]  # 超遠鏡頭下它在輸出圖上的位置
    assert overlap_suggest([far], "side", box, camera="xfar")["id"] == "o1"
    assert overlap_suggest([far], "side", box) is None
    px = {"id": "o2", "kind": "box", "label": "主角", "x": 160, "y": 90, "w": 16, "h": 16}
    assert overlap_suggest([px], "side", [0, 0, 64, 64], pixel=True, camera="far")["id"] == "o2"


def test_dig_out_fills_asset_with_surroundings():
    from artstyle.mockup.compose import dig_out, on_white
    grey = np.full((60, 60, 3), 200, np.uint8)
    grey[20:40, 20:40] = (0, 0, 255)  # 灰盒圖上畫著素材
    layer = np.zeros((60, 60, 4), np.uint8)
    layer[20:40, 20:40, 3] = 255
    out = dig_out(grey, layer, pad=2)
    assert np.abs(out[30, 30].astype(int) - 200).max() < 10
    assert (dig_out(grey, np.zeros((60, 60, 4), np.uint8)) == grey).all()
    px = np.array([[[255, 0, 0, 0], [0, 0, 255, 255]]], np.uint8)
    assert on_white(px).tolist() == [[[255, 255, 255], [0, 0, 255]]]
