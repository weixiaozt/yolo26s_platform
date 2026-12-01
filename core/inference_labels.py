"""Unicode, high-contrast labels for inference preview images."""

from functools import lru_cache
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont

_TAG_BACKGROUND = (19, 22, 26)


def _luminance(rgb):
    def linear(channel):
        value = channel/255
        return value/12.92 if value <= .04045 else ((value+.055)/1.055)**2.4
    return sum(weight*linear(channel) for weight,channel in zip((.2126,.7152,.0722),rgb))


@lru_cache(maxsize=48)
def readable_detection_color(bgr):
    """Share one class color between its box and dark-backed text."""
    threshold = 4.5*(_luminance(_TAG_BACKGROUND)+.05)-.05
    for step in range(11):
        candidate = tuple(round(c+(255-c)*step/10) for c in bgr)
        if _luminance(candidate[::-1]) >= threshold:
            return candidate
    return (255,255,255)


@lru_cache(maxsize=24)
def _font(size):
    web = Path(__file__).resolve().parents[1] / 'web'
    for path in (web/'public/fonts/ChillRoundF.ttf', web/'dist/fonts/ChillRoundF.ttf',
                 Path('C:/Windows/Fonts/msyh.ttc')):
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def detection_label(name, class_id, score):
    name = str(name or '').strip()
    if not name or re.fullmatch(r'C\d+', name, re.IGNORECASE):
        name = f'类别 {class_id}'
    return f'{name} {100*score:.1f}%'


def draw_detection_labels(image, labels):
    """Draw (left, top, BGR color, text) tags without altering boxes or masks."""
    height, width = image.shape[:2]
    if not height or not width:
        return image
    font_size = max(8, round(max(height, width)*0.008))
    font = _font(font_size)
    padding = max(2, font_size//5)
    placed = []
    scale = np.iinfo(image.dtype).max/255 if image.dtype.kind == 'u' else 1
    for anchor_x, anchor_y, color, text in labels:
        l, t, r, b = font.getbbox(text)
        tag_width = min(width, r-l+3*padding)
        tag_height = min(height, b-t+2*padding)
        x = min(max(0, int(anchor_x)), width-tag_width)
        y0 = int(anchor_y)
        positions = [y0-tag_height, y0]
        positions.extend(y0 + tag_height*i for i in range(1, 7))
        positions = [min(max(0, y), height-tag_height) for y in positions]
        y = next((y for y in positions if all(x+tag_width <= px or x >= pr or
                                               y+tag_height <= py or y >= pb
                                               for px,py,pr,pb in placed)), positions[0])
        placed.append((x,y,x+tag_width,y+tag_height))

        tag = Image.new('RGB', (tag_width,tag_height), _TAG_BACKGROUND)
        painter = ImageDraw.Draw(tag)
        rgb = readable_detection_color(color)[::-1]
        painter.rectangle((0,0,padding-1,tag_height-1), fill=rgb)
        painter.text((2*padding-l,padding-t),text,font=font,fill=rgb)
        pixels = np.asarray(tag)[:,:,::-1]
        image[y:y+tag_height,x:x+tag_width,:3] = pixels if scale == 1 else pixels*scale
    return image
