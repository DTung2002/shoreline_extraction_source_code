from pathlib import Path

import numpy as np
from PIL import Image


def rgb_to_uint8(rgb):
    rgb = np.asarray(rgb, dtype=np.float32)
    rgb = np.clip(rgb, 0.0, 1.0)
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=1.0, neginf=0.0)
    # Ensure C-contiguous layout for OpenCV and other C-based libraries
    return np.ascontiguousarray(np.round(rgb * 255.0).astype(np.uint8))


def _downsample_rgb_and_shorelines(rgb, shorelines, max_dim=2048):
    height, width = rgb.shape[:2]
    step = max(1, int(np.ceil(max(height, width) / float(max_dim))))
    if step == 1:
        return rgb, shorelines

    rgb_small = rgb[::step, ::step, :]
    if shorelines is None:
        return rgb_small, shorelines

    scaled_shorelines = []
    for line in shorelines:
        if len(line) < 2:
            scaled_shorelines.append(line)
            continue
        scaled_shorelines.append(np.asarray(line, dtype=np.float32) / float(step))
    return rgb_small, scaled_shorelines


def _save_image(img, out_path):
    suffix = out_path.suffix.lower()
    if suffix == ".png":
        img.save(out_path, format="PNG", optimize=True, compress_level=6)
    else:
        img.save(out_path, format="JPEG", quality=96, optimize=True, subsampling=0)


def export_simple_viewer(shorelines, rgb, out_path, input_out_path=None, extra_out_paths=None, max_dim=2048):
    out_path = Path(out_path)
    if not out_path.suffix:
        out_path = out_path.with_suffix(".png")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    normalized_extra_out_paths = []
    for path in extra_out_paths or []:
        extra_out_path = Path(path)
        if not extra_out_path.suffix:
            extra_out_path = extra_out_path.with_suffix(".png")
        extra_out_path.parent.mkdir(parents=True, exist_ok=True)
        normalized_extra_out_paths.append(extra_out_path)
    extra_out_paths = normalized_extra_out_paths

    rgb, shorelines = _downsample_rgb_and_shorelines(rgb, shorelines, max_dim=max_dim)
    rgb_uint8 = rgb_to_uint8(rgb)

    if input_out_path:
        input_out_path = Path(input_out_path)
        if not input_out_path.suffix:
            input_out_path = input_out_path.with_suffix(".png")
        input_out_path.parent.mkdir(parents=True, exist_ok=True)
        _save_image(Image.fromarray(rgb_uint8), input_out_path)

    try:
        import cv2

        if shorelines is not None:
            for line in shorelines:
                if len(line) < 2:
                    continue
                pts = np.array(line, np.int32).reshape((-1, 1, 2))
                cv2.polylines(rgb_uint8, [pts], isClosed=False, color=(255, 0, 0), thickness=4, lineType=cv2.LINE_AA)
    except ImportError:
        from PIL import ImageDraw

        img = Image.fromarray(rgb_uint8)
        draw = ImageDraw.Draw(img)
        if shorelines is not None:
            for line in shorelines:
                if len(line) >= 2:
                    draw.line([(x, y) for x, y in line], fill=(255, 0, 0), width=4)
        _save_image(img, out_path)
        for extra_out_path in extra_out_paths:
            _save_image(img, extra_out_path)
        return out_path

    rendered = Image.fromarray(rgb_uint8)
    _save_image(rendered, out_path)
    for extra_out_path in extra_out_paths:
        _save_image(rendered, extra_out_path)
    return out_path
