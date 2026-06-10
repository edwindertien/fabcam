#!/usr/bin/env python3
"""
Touchscreen calibration utility for FabLab Camera.
Displays crosshair targets, collects raw touch data,
computes scaling/inversion/swap flags and saves to settings.json.
"""

from PIL import Image, ImageDraw, ImageFont
import struct
import fcntl
import json
import os
import time

W, H        = 480, 320
FB_DEV      = '/dev/fb0'
from find_touch import find_touch_device
TOUCH_DEV   = find_touch_device()
SETTINGS    = '/home/pi/settings.json'
FONT_PATH   = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
MARGIN      = 40
EVIOCGRAB   = 0x40044590

TARGETS = [
    (MARGIN,       MARGIN,       'TOP-LEFT'),
    (W - MARGIN,   MARGIN,       'TOP-RIGHT'),
    (W - MARGIN,   H - MARGIN,   'BOTTOM-RIGHT'),
    (MARGIN,       H - MARGIN,   'BOTTOM-LEFT'),
    (W // 2,       H // 2,       'CENTRE'),
]

def load_font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except:
        return ImageFont.load_default()

def to_bgra(img):
    r, g, b = img.convert('RGB').split()
    a = Image.new('L', img.size, 255)
    return Image.merge('RGBA', (b, g, r, a)).tobytes()

def write_fb(fb, img):
    fb.seek(0)
    fb.write(to_bgra(img))
    fb.flush()

def load_settings():
    if os.path.exists(SETTINGS):
        with open(SETTINGS) as f:
            return json.load(f)
    return {}

def save_settings(data):
    existing = load_settings()
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(existing.get(k), dict):
            existing[k].update(v)
        else:
            existing[k] = v
    with open(SETTINGS, 'w') as f:
        json.dump(existing, f, indent=2)

def draw_target(screen_x, screen_y, label, step, total):
    img  = Image.new('RGB', (W, H), (20, 20, 20))
    draw = ImageDraw.Draw(img)
    draw.text((W//2, 24), 'Touch the crosshair',
              font=load_font(18), fill=(255,255,255), anchor='mm')
    draw.text((W//2, 50), f'Step {step} of {total}:  {label}',
              font=load_font(14), fill=(180,180,0), anchor='mm')

    size = 22
    col  = (0, 220, 100)
    draw.line([screen_x-size, screen_y, screen_x+size, screen_y],
              fill=col, width=2)
    draw.line([screen_x, screen_y-size, screen_x, screen_y+size],
              fill=col, width=2)
    draw.ellipse([screen_x-6, screen_y-6, screen_x+6, screen_y+6],
                 outline=col, width=2)

    bar_w = int((W-40) * step / total)
    draw.rectangle([20, H-20, W-20, H-8], outline=(100,100,100), width=1)
    draw.rectangle([20, H-20, 20+bar_w, H-8], fill=(0,180,80))
    return img

def show_message(fb, title, sub=None, colour=(0,180,80)):
    img  = Image.new('RGB', (W, H), (20,20,20))
    draw = ImageDraw.Draw(img)
    draw.text((W//2, H//2-20), title,
              font=load_font(24), fill=colour, anchor='mm')
    if sub:
        draw.text((W//2, H//2+20), sub,
                  font=load_font(15), fill=(200,200,200), anchor='mm')
    write_fb(fb, img)

def wait_for_touch():
    x = y = None
    with open(TOUCH_DEV, 'rb') as f:
        fcntl.ioctl(f, EVIOCGRAB, 1)
        try:
            while True:
                data = f.read(16)
                if len(data) < 16:
                    continue
                _, _, ev_type, ev_code, ev_value = \
                    struct.unpack('llHHi', data)
                if ev_type == 3:
                    if ev_code == 0:   x = ev_value
                    elif ev_code == 1: y = ev_value
                    elif ev_code == 24 and ev_value > 0:
                        if x is not None and y is not None:
                            return (x, y)
        finally:
            fcntl.ioctl(f, EVIOCGRAB, 0)

def compute_calibration(raw_points):
    raw_xs = [p[0] for p in raw_points]
    raw_ys = [p[1] for p in raw_points]

    x_min = min(raw_xs)
    x_max = max(raw_xs)
    y_min = min(raw_ys)
    y_max = max(raw_ys)

    # Detect swapped axes
    x_range_h = abs(raw_points[1][0] - raw_points[0][0])
    y_range_h = abs(raw_points[1][1] - raw_points[0][1])
    axes_swapped = y_range_h > x_range_h

    if axes_swapped:
        left_raw_x   = raw_points[0][1]
        right_raw_x  = raw_points[1][1]
        x_inverted   = left_raw_x > right_raw_x
        top_raw_y    = raw_points[0][0]
        bottom_raw_y = raw_points[3][0]
        y_inverted   = top_raw_y < bottom_raw_y
    else:
        left_raw_x   = raw_points[0][0]
        right_raw_x  = raw_points[1][0]
        x_inverted   = left_raw_x > right_raw_x
        top_raw_y    = raw_points[0][1]
        bottom_raw_y = raw_points[3][1]
        y_inverted   = top_raw_y > bottom_raw_y

    return {
        'x_min':        x_min,
        'x_max':        x_max,
        'y_min':        y_min,
        'y_max':        y_max,
        'x_inverted':   x_inverted,
        'y_inverted':   y_inverted,
        'axes_swapped': axes_swapped,
    }

def run_calibration():
    fb = open(FB_DEV, 'wb')
    show_message(fb, 'Touch Calibration',
                 'Follow the crosshairs', (255,180,0))
    time.sleep(2)

    raw_points = []
    for i, (sx, sy, label) in enumerate(TARGETS):
        write_fb(fb, draw_target(sx, sy, label, i+1, len(TARGETS)))
        print(f'Waiting: {label}')
        raw = wait_for_touch()
        raw_points.append(raw)
        print(f'  raw: {raw}')
        show_message(fb, '\u2713  Got it!', colour=(0,200,80))
        time.sleep(0.6)

    calib = compute_calibration(raw_points[:4])
    print(f'Calibration: {calib}')
    save_settings({'touch': calib})

    flags = []
    if calib['x_inverted']:   flags.append('X inv')
    if calib['y_inverted']:   flags.append('Y inv')
    if calib['axes_swapped']: flags.append('swapped')
    flag_str = ', '.join(flags) if flags else 'none'

    show_message(fb, 'Calibration saved!',
                 f'flags: {flag_str}', (0,200,80))
    time.sleep(3)
    fb.close()
    print('Done.')

if __name__ == '__main__':
    run_calibration()
