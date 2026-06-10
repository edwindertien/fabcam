#!/usr/bin/env python3
"""
FabLab Camera App
Continuous preview → capture → confirm (YES/NO) → save → sync
Display: 480x320 framebuffer via Pillow + numpy
Camera: picamera (legacy stack), multi-module support
Touch: ADS7846 auto-detected via find_touch.py
GPIO: power button (GPIO12, Pin 32) + shutter button (GPIO16, Pin 36)
"""

import picamera
from PIL import Image, ImageDraw, ImageFont
import numpy as np
import io
import time
import os
import threading
import struct
import fcntl
import select
import json
import subprocess
from datetime import datetime

from find_touch      import find_touch_device
from sync            import sync_photo, sync_all_pending
from settings_screen import SettingsScreen

TOUCH_DEV = find_touch_device()

# ── Config ──────────────────────────────────────────────
W, H        = 480, 320
FB_DEV      = '/dev/fb0'
PHOTO_DIR   = '/home/pi/photos'
SETTINGS    = '/home/pi/settings.json'
FONT_PATH   = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'

EVIOCGRAB     = 0x40044590
PIN_SHUTTER   = 16
PIN_POWER     = 12
SHUTDOWN_HOLD = 2.0

COL_BG      = (20,  20,  20)
COL_WHITE   = (255, 255, 255)
COL_GREEN   = (40,  180,  80)
COL_RED     = (180,  50,  50)
COL_ACCENT  = (255, 180,   0)
COL_GRAY    = (150, 150, 150)

BTN_CX       = W // 2
BTN_CY       = H - 44
BTN_R_OUTER  = 30
BTN_R_INNER  = 23
BTN_HIT_R    = 38
SHUTTER_RECT = (BTN_CX - BTN_HIT_R, BTN_CY - BTN_HIT_R,
                BTN_CX + BTN_HIT_R, BTN_CY + BTN_HIT_R)
GEAR_RECT    = (W - 44, 0, W, 32)

CAMERA_MODULES = {
    'v1': {
        'name':    'Camera v1 (OV5647)',
        'max_res': (2592, 1944),
        'modes':   [
            ('5MP  2592x1944', 2592, 1944),
            ('HD   1296x972',  1296,  972),
            ('VGA   640x480',   640,  480),
        ],
    },
    'v1_noir': {
        'name':    'Camera v1 NoIR (OV5647)',
        'max_res': (2592, 1944),
        'modes':   [
            ('5MP  2592x1944', 2592, 1944),
            ('HD   1296x972',  1296,  972),
            ('VGA   640x480',   640,  480),
        ],
    },
    'v2': {
        'name':    'Camera v2 (IMX219)',
        'max_res': (3280, 2464),
        'modes':   [
            ('8MP  3280x2464', 3280, 2464),
            ('FHD  1920x1080', 1920, 1080),
            ('HD   1640x1232', 1640, 1232),
            ('VGA   640x480',   640,  480),
        ],
    },
    'v2_noir': {
        'name':    'Camera v2 NoIR (IMX219)',
        'max_res': (3280, 2464),
        'modes':   [
            ('8MP  3280x2464', 3280, 2464),
            ('FHD  1920x1080', 1920, 1080),
            ('HD   1640x1232', 1640, 1232),
            ('VGA   640x480',   640,  480),
        ],
    },
    'hq': {
        'name':    'HQ Camera (IMX477)',
        'max_res': (4056, 3040),
        'modes':   [
            ('12MP 4056x3040', 4056, 3040),
            ('4K   3840x2160', 3840, 2160),
            ('FHD  1920x1080', 1920, 1080),
            ('HD   1640x1232', 1640, 1232),
        ],
    },
}

# ── Settings ─────────────────────────────────────────────
def load_settings():
    if os.path.exists(SETTINGS):
        with open(SETTINGS) as f:
            return json.load(f)
    return {}

def get_camera_config():
    cfg = load_settings().get('camera', {})
    res_str = cfg.get('capture_resolution', '1296x972')
    try:
        cw, ch = [int(v) for v in res_str.lower().split('x')]
    except:
        cw, ch = 1296, 972
    return {
        'module':    cfg.get('module', 'v1'),
        'capture_w': cw,
        'capture_h': ch,
        'rotation':  int(cfg.get('rotation', 0)),
        'quality':   int(cfg.get('quality', 90)),
    }

# ── Helpers ──────────────────────────────────────────────
def load_font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except:
        return ImageFont.load_default()

def to_bgra(img_rgb):
    arr  = np.array(img_rgb)
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[..., 0] = arr[..., 2]
    bgra[..., 1] = arr[..., 1]
    bgra[..., 2] = arr[..., 0]
    bgra[..., 3] = 255
    return bgra.tobytes()

def write_fb(fb, img_rgb):
    fb.seek(0)
    fb.write(to_bgra(img_rgb.convert('RGB')))
    fb.flush()

def draw_button(draw, x, y, w, h, label, colour, font):
    draw.rectangle([x, y, x+w, y+h], fill=colour)
    draw.rectangle([x, y, x+w, y+h], outline=COL_WHITE, width=1)
    draw.text((x+w//2, y+h//2), label,
              font=font, fill=COL_WHITE, anchor='mm')

def point_in_rect(pt, rect):
    x, y = pt
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

# ── Touch input ──────────────────────────────────────────
_interrupt_r, _interrupt_w = os.pipe()

def interrupt_touch():
    try:
        os.write(_interrupt_w, b'\x00')
    except:
        pass

def read_touch():
    settings = load_settings()
    c        = settings.get('touch', {})
    X_MIN = c.get('x_min',        550)
    X_MAX = c.get('x_max',       3650)
    Y_MIN = c.get('y_min',        430)
    Y_MAX = c.get('y_max',       3830)
    X_INV = c.get('x_inverted',  False)
    Y_INV = c.get('y_inverted',   True)
    SWAP  = c.get('axes_swapped', False)

    try:
        x = y = None
        with open(TOUCH_DEV, 'rb') as f:
            fcntl.ioctl(f, EVIOCGRAB, 1)
            try:
                while True:
                    ready, _, _ = select.select(
                        [f, _interrupt_r], [], [], 1.0)
                    if not ready:
                        continue
                    if _interrupt_r in ready:
                        os.read(_interrupt_r, 1)
                        return None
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
                                if SWAP:
                                    rx, ry = y, x
                                    nx = (rx - Y_MIN) / (Y_MAX - Y_MIN)
                                    ny = (ry - X_MIN) / (X_MAX - X_MIN)
                                    ny = 1.0 - ny
                                else:
                                    nx = (x - X_MIN) / (X_MAX - X_MIN)
                                    ny = (y - Y_MIN) / (Y_MAX - Y_MIN)
                                if X_INV: nx = 1.0 - nx
                                if Y_INV: ny = 1.0 - ny
                                sx = max(0, min(W-1, int(nx * W)))
                                sy = max(0, min(H-1, int(ny * H)))
                                return (sx, sy)
            finally:
                try:
                    fcntl.ioctl(f, EVIOCGRAB, 0)
                except:
                    pass
    except Exception as e:
        print(f'[touch] error: {e}')
        time.sleep(0.1)
        return None

# ── UI overlay ───────────────────────────────────────────
def make_ui_overlay():
    overlay = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    draw    = ImageDraw.Draw(overlay)
    draw.rectangle([0, 0, W, 28], fill=(0, 0, 0, 200))
    draw.text((W-12, 14), '\u2699',
              font=load_font(16), fill=COL_WHITE+(255,), anchor='rm')
    cx, cy = BTN_CX, BTN_CY
    draw.ellipse([cx-BTN_R_OUTER, cy-BTN_R_OUTER,
                  cx+BTN_R_OUTER, cy+BTN_R_OUTER],
                 fill=(200, 200, 200, 220))
    draw.ellipse([cx-BTN_R_INNER, cy-BTN_R_INNER,
                  cx+BTN_R_INNER, cy+BTN_R_INNER],
                 fill=(255, 255, 255, 255))
    return overlay

# ── Screens ──────────────────────────────────────────────
def draw_splash(message, sub=None):
    img  = Image.new('RGB', (W, H), COL_BG)
    draw = ImageDraw.Draw(img)
    draw.text((W//2, H//2-24), 'FabLab Cam',
              font=load_font(36), fill=COL_ACCENT, anchor='mm')
    if message:
        draw.text((W//2, H//2+22), message,
                  font=load_font(18), fill=COL_WHITE, anchor='mm')
    if sub:
        draw.text((W//2, H//2+52), sub,
                  font=load_font(16), fill=COL_GRAY, anchor='mm')
    return img

def draw_shutdown():
    img  = Image.new('RGB', (W, H), COL_BG)
    draw = ImageDraw.Draw(img)
    draw.text((W//2, H//2-40), 'FabLab Cam',
              font=load_font(36), fill=COL_ACCENT, anchor='mm')
    draw.text((W//2, H//2+10), 'Shutting down\u2026',
              font=load_font(18), fill=COL_WHITE, anchor='mm')
    draw.text((W//2, H//2+40), 'Safe to unplug in 10s',
              font=load_font(15), fill=COL_GRAY, anchor='mm')
    draw.text((W//2, H//2+66), 'Reconnect power to restart',
              font=load_font(14), fill=(100, 100, 100), anchor='mm')
    return img

def draw_viewfinder(preview_img, overlay, status=None,
                    sync_status=None, cam_cfg=None):
    img  = preview_img.copy().convert('RGBA')
    img.paste(overlay, mask=overlay.split()[3])
    draw = ImageDraw.Draw(img)
    now  = datetime.now().strftime('%H:%M   %d-%m-%Y')
    draw.text((8, 14), now,
              font=load_font(13), fill=COL_WHITE, anchor='lm')
    if cam_cfg:
        res = f"{cam_cfg['capture_w']}x{cam_cfg['capture_h']}"
        draw.text((W//2, 14), res,
                  font=load_font(11), fill=COL_GRAY, anchor='mm')
    if sync_status == 'syncing':
        draw.ellipse([W-52, 6, W-42, 16], fill=(255, 180, 0))
    elif sync_status == 'ok':
        draw.ellipse([W-52, 6, W-42, 16], fill=COL_GREEN)
    elif sync_status == 'error':
        draw.ellipse([W-52, 6, W-42, 16], fill=COL_RED)
    if status:
        draw.rectangle([0, H-48, W, H-28], fill=(0, 0, 0))
        draw.text((W//2, H-38), status,
                  font=load_font(14), fill=COL_ACCENT, anchor='mm')
    return img.convert('RGB')

def draw_confirm(frozen_img):
    img     = frozen_img.copy().convert('RGB')
    overlay = Image.new('RGB', (W, H), (0, 0, 0))
    img     = Image.blend(img, overlay, alpha=0.45)
    draw    = ImageDraw.Draw(img)
    font    = load_font(22)
    draw.text((W//2, H//2-56), 'Save this photo?',
              font=font, fill=COL_WHITE, anchor='mm')
    yes_x, yes_y, yes_w, yes_h = 50, H//2-14, 150, 52
    draw_button(draw, yes_x, yes_y, yes_w, yes_h,
                'YES  \u2713', COL_GREEN, font)
    no_x, no_y, no_w, no_h = W-200, H//2-14, 150, 52
    draw_button(draw, no_x, no_y, no_w, no_h,
                'NO  \u2717', COL_RED, font)
    draw.text((W//2, H-16), 'tap to choose',
              font=load_font(14), fill=COL_GRAY, anchor='mm')
    yes_rect = (yes_x, yes_y, yes_x+yes_w, yes_y+yes_h)
    no_rect  = (no_x,  no_y,  no_x+no_w,  no_y+no_h)
    return img, yes_rect, no_rect

# ── Save photo ────────────────────────────────────────────
def capture_photo(cam, cam_cfg):
    """
    Capture a full-resolution photo NOW and return the path.
    Switches resolution, captures, switches back.
    Called at shutter press time, not at YES time.
    """
    os.makedirs(PHOTO_DIR, exist_ok=True)
    filename = datetime.now().strftime('%Y%m%d_%H%M%S.jpg')
    path     = os.path.join(PHOTO_DIR, filename)
    cw, ch   = cam_cfg['capture_w'], cam_cfg['capture_h']

    cam.resolution = (cw, ch)
    time.sleep(0.3)   # let sensor settle at new resolution
    cam.capture(path, format='jpeg', quality=cam_cfg['quality'])
    print(f'[camera] Captured {cw}x{ch}: {path}')
    cam.resolution = (W, H)
    time.sleep(0.3)   # settle back to preview resolution
    return path

def discard_photo(path):
    """Delete a captured photo if user taps NO."""
    try:
        os.remove(path)
        print(f'[camera] Discarded: {path}')
    except:
        pass

# ── FPS counter ───────────────────────────────────────────
class FPS:
    def __init__(self):
        self.t = time.time()
        self.n = 0
    def tick(self):
        self.n += 1
        if self.n % 30 == 0:
            now = time.time()
            print(f'[fps] {30/(now-self.t):.1f}')
            self.t = now

# ── Settings runner (own thread) ─────────────────────────
def run_settings(fb, write_fb_fn, draw_splash_fn, camera_modules):
    """
    Run the settings screen in a completely separate thread.
    Owns the framebuffer and touch device exclusively.
    Returns when user taps Back or Quit.
    Returns 'quit' if user chose Quit, 'close' otherwise.
    """
    screen = SettingsScreen(
        write_fb_fn, fb, draw_splash_fn,
        camera_modules=camera_modules)
    screen.open()

    result_holder = [None]

    while result_holder[0] is None:
        # Read touch directly — we own the device here
        pt = read_touch()
        if pt is None:
            continue
        print(f'[settings] touch={pt}')
        result = screen.handle_touch(pt)
        print(f'[settings] result={result}')
        if result in ('close', 'quit'):
            result_holder[0] = result
        elif result == 'calibrate':
            # Release touch grab, run calibration, re-open settings
            interrupt_touch()
            time.sleep(0.15)
            subprocess.run(['python3', '/home/pi/calibrate.py'])
            # Redraw settings after calibration
            screen.open()

    return result_holder[0]

# ── Main app ──────────────────────────────────────────────
def main():
    os.makedirs(PHOTO_DIR, exist_ok=True)

    fb = open(FB_DEV, 'wb')
    write_fb(fb, draw_splash('Starting up\u2026'))
    time.sleep(2)

    sync_all_pending(
        on_done=lambda n: print(f'[sync] Boot sync done: {n}'))

    # ── GPIO ─────────────────────────────────────────────
    gpio_shutter  = threading.Event()
    gpio_shutdown = threading.Event()
    GPIO = None

    try:
        import RPi.GPIO as GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        GPIO.setup(PIN_SHUTTER, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        GPIO.setup(PIN_POWER,   GPIO.IN, pull_up_down=GPIO.PUD_UP)

        def shutter_cb(channel):
            gpio_shutter.set()

        GPIO.add_event_detect(PIN_SHUTTER, GPIO.FALLING,
                              callback=shutter_cb, bouncetime=300)

        def power_monitor():
            while True:
                if GPIO.input(PIN_POWER) == GPIO.LOW:
                    t0 = time.time()
                    while GPIO.input(PIN_POWER) == GPIO.LOW:
                        if time.time()-t0 >= SHUTDOWN_HOLD:
                            gpio_shutdown.set()
                            return
                        time.sleep(0.05)
                time.sleep(0.05)

        threading.Thread(target=power_monitor, daemon=True).start()
        print(f'[gpio] Ready (shutter=GPIO{PIN_SHUTTER}, '
              f'power=GPIO{PIN_POWER})')

    except Exception as e:
        print(f'[gpio] Not available: {e}')

    # ── Camera ───────────────────────────────────────────
    ui_overlay  = make_ui_overlay()
    sync_status = None
    sync_until  = 0
    cam_cfg     = get_camera_config()

    print(f'[camera] Capture: '
          f'{cam_cfg["capture_w"]}x{cam_cfg["capture_h"]} '
          f'q={cam_cfg["quality"]}')

    with picamera.PiCamera() as cam:
        cam.resolution = (W, H)
        cam.framerate  = 30
        cam.rotation   = cam_cfg['rotation']
        time.sleep(2)

        state        = 'viewfinder'
        frozen_img   = None
        pending_path = None   # full-res photo captured at shutter press
        yes_rect     = None
        no_rect      = None
        status_msg   = None
        status_until = 0

        touch_queue = []
        touch_lock  = threading.Lock()
        touch_stop  = threading.Event()
        fps         = FPS()

        def touch_listener(stop_event):
            while not stop_event.is_set():
                pt = read_touch()
                if pt:
                    with touch_lock:
                        touch_queue.append(pt)

        def start_touch_listener():
            touch_stop.clear()
            t = threading.Thread(
                target=touch_listener,
                args=(touch_stop,),
                daemon=True)
            t.start()
            return t

        def stop_touch_listener():
            touch_stop.set()
            interrupt_touch()   # unblock any pending read
            time.sleep(0.3)     # wait for thread to exit read_touch

        touch_thread = start_touch_listener()
        print('[camera] Running.')

        for frame_buf in cam.capture_continuous(
                io.BytesIO(), format='rgb',
                use_video_port=True, resize=(W, H)):

            # ── Shutdown ──────────────────────────────────
            if gpio_shutdown.is_set():
                write_fb(fb, draw_shutdown())
                time.sleep(4)
                fb.close()
                if GPIO: GPIO.cleanup()
                subprocess.run(['sudo', 'shutdown', '-h', 'now'])
                return

            frame_buf.seek(0)
            raw = Image.frombytes('RGB', (W, H), frame_buf.read())
            frame_buf.seek(0)
            frame_buf.truncate()

            fps.tick()

            # Reload config live
            cam_cfg = get_camera_config()
            if cam.rotation != cam_cfg['rotation']:
                cam.rotation = cam_cfg['rotation']

            # Expire indicators
            if sync_status in ('ok', 'error') and time.time() > sync_until:
                sync_status = None
            if status_msg and time.time() > status_until:
                status_msg = None

            # Touch events
            touch = None
            with touch_lock:
                if touch_queue:
                    touch = touch_queue.pop(0)

            if gpio_shutter.is_set():
                gpio_shutter.clear()
                touch = (BTN_CX, BTN_CY)

            # ── Viewfinder ────────────────────────────────
            if state == 'viewfinder':

                if touch and point_in_rect(touch, GEAR_RECT):
                    # Fully stop touch listener before settings
                    stop_touch_listener()

                    # Run settings — owns touch device exclusively
                    result = run_settings(
                        fb, write_fb, draw_splash,
                        CAMERA_MODULES)

                    if result == 'quit':
                        write_fb(fb, draw_splash(
                            'Goodbye!', 'App stopped'))
                        time.sleep(1.5)
                        fb.close()
                        if GPIO: GPIO.cleanup()
                        return

                    # Restart touch listener
                    with touch_lock:
                        touch_queue.clear()
                    touch_thread = start_touch_listener()
                    continue

                if touch and point_in_rect(touch, SHUTTER_RECT):
                    # Freeze the preview frame for the confirm screen
                    frozen_img = raw.copy()
                    # Show brief flash so user knows capture is happening
                    write_fb(fb, draw_splash('Capturing…'))
                    # Capture full-res photo NOW
                    pending_path = capture_photo(cam, cam_cfg)
                    # Show confirm screen with frozen preview
                    img, yes_rect, no_rect = draw_confirm(frozen_img)
                    write_fb(fb, img)
                    state = 'confirm'
                    continue

                write_fb(fb, draw_viewfinder(
                    raw, ui_overlay, status_msg, sync_status, cam_cfg))

            # ── Confirm ───────────────────────────────────
            elif state == 'confirm':

                if touch:
                    if point_in_rect(touch, yes_rect):
                        path = pending_path
                        write_fb(fb, draw_splash(
                            'Photo saved!', os.path.basename(path)))

                        sync_status = 'syncing'

                        def _on_ok(p):
                            nonlocal sync_status, sync_until
                            sync_status = 'ok'
                            sync_until  = time.time() + 4

                        def _on_err(p, r):
                            nonlocal sync_status, sync_until
                            print(f'[sync] error: {r}')
                            sync_status = 'error'
                            sync_until  = time.time() + 6

                        sync_photo(path,
                                   on_success=_on_ok,
                                   on_error=_on_err)

                        time.sleep(1.5)
                        status_msg   = 'Photo saved \u2713'
                        status_until = time.time() + 3
                        state        = 'viewfinder'

                    elif point_in_rect(touch, no_rect):
                        discard_photo(pending_path)
                        pending_path = None
                        state = 'viewfinder'

                else:
                    img, yes_rect, no_rect = draw_confirm(frozen_img)
                    write_fb(fb, img)

    fb.close()
    if GPIO: GPIO.cleanup()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n[camera] Interrupted')
    finally:
        os.system('setterm -reset 2>/dev/null')
