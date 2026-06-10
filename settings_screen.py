#!/usr/bin/env python3
"""
FabLab Camera — settings screen.
Opened when gear icon tapped. camera.py sets fb_paused before opening
so this screen owns the framebuffer exclusively.

States: menu | wifi_list | wifi_pw | ip | sync | camera
"""

from PIL import Image, ImageDraw, ImageFont
import subprocess
import threading
import json
import os
import time

W, H       = 480, 320
SETTINGS   = '/home/pi/settings.json'
FONT_PATH  = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'

COL_BG     = (20,  20,  20)
COL_WHITE  = (255, 255, 255)
COL_ACCENT = (255, 180,   0)
COL_GRAY   = (150, 150, 150)
COL_GREEN  = (40,  180,  80)
COL_RED    = (180,  50,  50)
COL_DARK   = (40,   40,  40)
COL_SEL    = (60,   80, 120)

def load_font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except:
        return ImageFont.load_default()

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

# ── UI primitives ────────────────────────────────────────
def draw_header(draw, title):
    draw.rectangle([0, 0, W, 32], fill=(0, 0, 0))
    draw.text((W//2, 16), title,
              font=load_font(15), fill=COL_WHITE, anchor='mm')
    draw.text((12, 16), '\u2190 back',
              font=load_font(12), fill=COL_GRAY, anchor='lm')
    return (0, 0, 90, 32)

def draw_list_item(draw, y, label, sub=None, selected=False):
    """Compact list item — 40px tall with optional subtitle."""
    h  = 40 if not sub else 48
    bg = COL_SEL if selected else COL_DARK
    draw.rectangle([0, y, W, y+h], fill=bg)
    draw.line([0, y+h, W, y+h], fill=(60, 60, 60), width=1)
    if sub:
        draw.text((12, y+10), label,
                  font=load_font(14), fill=COL_WHITE)
        draw.text((12, y+28), sub,
                  font=load_font(11), fill=COL_GRAY)
    else:
        draw.text((12, y+h//2), label,
                  font=load_font(14), fill=COL_WHITE, anchor='lm')
    return (0, y, W, y+h)

# ── Keyboard ─────────────────────────────────────────────
KEYBOARD_ROWS = [
    list('1234567890'),
    list('qwertyuiop'),
    list('asdfghjkl'),
    list('zxcvbnm'),
]

def draw_keyboard(draw, typed, prompt):
    hits    = {}
    key_w   = 42
    key_h   = 34
    key_gap = 3
    kb_top  = 96

    draw.rectangle([0, 0, W, 36], fill=(0, 0, 0))
    draw.text((W//2, 18), prompt,
              font=load_font(12), fill=COL_GRAY, anchor='mm')

    draw.rectangle([8, 40, W-8, 76], fill=COL_DARK)
    draw.rectangle([8, 40, W-8, 76], outline=(100,100,100), width=1)
    display = typed[-30:] if len(typed) > 30 else typed
    draw.text((14, 58), display + '|',
              font=load_font(14), fill=COL_WHITE, anchor='lm')

    for row_i, row in enumerate(KEYBOARD_ROWS):
        row_w   = len(row) * (key_w + key_gap) - key_gap
        start_x = (W - row_w) // 2
        y       = kb_top + row_i * (key_h + key_gap)
        for col_i, char in enumerate(row):
            x = start_x + col_i * (key_w + key_gap)
            draw.rectangle([x, y, x+key_w, y+key_h], fill=(70,70,70))
            draw.rectangle([x, y, x+key_w, y+key_h],
                           outline=(100,100,100), width=1)
            draw.text((x+key_w//2, y+key_h//2), char,
                      font=load_font(12), fill=COL_WHITE, anchor='mm')
            hits[char] = (x, y, x+key_w, y+key_h)

    y = kb_top + 4 * (key_h + key_gap)
    draw.rectangle([16,  y, 230, y+key_h], fill=(70,70,70))
    draw.text((123, y+key_h//2), 'space',
              font=load_font(12), fill=COL_WHITE, anchor='mm')
    hits['space'] = (16, y, 230, y+key_h)

    draw.rectangle([236, y, 336, y+key_h], fill=(100,50,50))
    draw.text((286, y+key_h//2), 'del',
              font=load_font(12), fill=COL_WHITE, anchor='mm')
    hits['del'] = (236, y, 336, y+key_h)

    draw.rectangle([342, y, 462, y+key_h], fill=COL_GREEN)
    draw.text((402, y+key_h//2), 'OK',
              font=load_font(12), fill=COL_WHITE, anchor='mm')
    hits['ok'] = (342, y, 462, y+key_h)

    return hits

# ── WiFi helpers ─────────────────────────────────────────
def scan_wifi():
    networks = []
    try:
        result = subprocess.run(
            ['sudo', 'nmcli', '-t', '-f', 'SSID,SIGNAL,ACTIVE',
             'dev', 'wifi', 'list', '--rescan', 'yes'],
            capture_output=True, text=True, timeout=15)
        if result.returncode == 0:
            seen = set()
            for line in result.stdout.strip().splitlines():
                parts = line.split(':')
                if len(parts) >= 3:
                    ssid   = parts[0].strip()
                    signal = int(parts[1]) if parts[1].isdigit() else 0
                    active = parts[2].strip().lower() == 'yes'
                    if ssid and ssid not in seen:
                        networks.append({'ssid': ssid,
                                         'signal': signal,
                                         'connected': active})
                        seen.add(ssid)
            networks.sort(key=lambda n: -n['signal'])
            return networks
    except Exception as e:
        print(f'[settings] nmcli error: {e}')
    try:
        result = subprocess.run(
            ['sudo', 'iwlist', 'wlan0', 'scan'],
            capture_output=True, text=True, timeout=15)
        seen = set()
        ssid = sig = None
        for line in result.stdout.splitlines():
            line = line.strip()
            if 'ESSID:' in line:
                ssid = line.split('"')[1] if '"' in line else None
            elif 'Signal level' in line:
                try: sig = int(line.split('=')[1].split(' ')[0])
                except: sig = 0
            if ssid and ssid not in seen:
                networks.append({'ssid': ssid, 'signal': sig or 0,
                                 'connected': False})
                seen.add(ssid)
                ssid = None
    except Exception as e:
        print(f'[settings] iwlist error: {e}')
    return networks

def connect_wifi(ssid, password):
    try:
        result = subprocess.run(
            ['sudo', 'nmcli', 'dev', 'wifi', 'connect',
             ssid, 'password', password],
            capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return True, 'Connected!'
        return False, (result.stderr.strip() or result.stdout.strip())[:60]
    except FileNotFoundError:
        pass
    except Exception as e:
        return False, str(e)[:60]
    try:
        conf = (f'\nnetwork={{\n    ssid="{ssid}"\n'
                f'    psk="{password}"\n    key_mgmt=WPA-PSK\n}}\n')
        with open('/etc/wpa_supplicant/wpa_supplicant.conf', 'a') as f:
            f.write(conf)
        subprocess.run(['sudo', 'wpa_cli', '-i', 'wlan0', 'reconfigure'],
                       timeout=10)
        return True, 'Reconnecting...'
    except Exception as e:
        return False, str(e)[:60]

def get_ip_info():
    info = {'ip': 'Not connected', 'ssid': 'Unknown', 'hostname': 'fabcam'}
    try:
        r = subprocess.run(['hostname', '-I'],
                           capture_output=True, text=True, timeout=3)
        ips = r.stdout.strip().split()
        if ips: info['ip'] = ips[0]
    except: pass
    try:
        r = subprocess.run(['iwgetid', '-r'],
                           capture_output=True, text=True, timeout=3)
        if r.stdout.strip(): info['ssid'] = r.stdout.strip()
    except: pass
    try:
        r = subprocess.run(['hostname'],
                           capture_output=True, text=True, timeout=3)
        info['hostname'] = r.stdout.strip()
    except: pass
    return info

# ── Settings screen controller ───────────────────────────
class SettingsScreen:
    def __init__(self, write_fb_fn, fb, draw_splash_fn=None,
                 camera_modules=None):
        self.write_fb       = write_fb_fn
        self.fb             = fb
        self.draw_splash    = draw_splash_fn
        self.camera_modules = camera_modules or {}
        self.state          = 'menu'
        self.networks       = []
        self.selected       = None
        self.typed          = ''
        self.kb_hits        = {}
        self.menu_rects     = {}
        self.net_rects      = {}
        # Current rendered frame — redrawn by camera loop tick
        self._current_img   = None
        self._img_lock      = threading.Lock()

    def open(self):
        self.state = 'menu'
        self._render_menu()

    def get_current_frame(self):
        """
        Called by camera loop every frame tick while in settings state.
        Returns the current settings screen image to write to fb.
        This prevents camera frames bleeding through between touches.
        """
        with self._img_lock:
            return self._current_img

    def _commit(self, img):
        """Store image and write to framebuffer."""
        with self._img_lock:
            self._current_img = img
        self.write_fb(self.fb, img)

    # ── Renderers ────────────────────────────────────────
    def _render_menu(self):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        back = draw_header(draw, 'Settings')

        settings = load_settings()
        cam_cfg  = settings.get('camera', {})
        mod_key  = cam_cfg.get('module', 'v1')
        res      = cam_cfg.get('capture_resolution', '1296x972')

        # 6 items × 40px + 32px header = 272px — fits comfortably
        items = [
            ('WiFi',        'Connect to a network'),
            ('IP / status', 'Network & sync info'),
            ('Sync',        'Server upload settings'),
            ('Camera',      f'{mod_key.upper()}  {res}'),
            ('Calibrate',   'Recalibrate touchscreen'),
            ('Quit app',    'Stop camera app'),
        ]
        self.menu_rects = {'back': back}
        y = 32
        for label, sub in items:
            rect = draw_list_item(draw, y, label, sub)
            self.menu_rects[label] = rect
            y += 40

        self._commit(img)

    def _render_wifi_list(self, scanning=False):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        back = draw_header(draw, 'WiFi networks')
        self.net_rects = {'back': back}

        if scanning:
            draw.text((W//2, H//2), 'Scanning\u2026',
                      font=load_font(20), fill=COL_ACCENT, anchor='mm')
        elif not self.networks:
            draw.text((W//2, H//2), 'No networks found',
                      font=load_font(16), fill=COL_GRAY, anchor='mm')
        else:
            y = 34
            for net in self.networks[:6]:
                bars = '\u2588' * max(1, net['signal'] // 25)
                sub  = f'{bars}' + (' connected' if net['connected'] else '')
                rect = draw_list_item(draw, y, net['ssid'], sub)
                self.net_rects[net['ssid']] = rect
                y += 40

        self._commit(img)

    def _render_wifi_pw(self):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        if self.selected == '__sync_target__':
            prompt = 'Enter sync host or URL:'
        else:
            prompt = f'Password for: {self.selected}'
        self.kb_hits = draw_keyboard(draw, self.typed, prompt)
        self._commit(img)

    def _render_ip(self):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        back = draw_header(draw, 'Network status')
        self.menu_rects = {'back': back}

        info = get_ip_info()
        cfg  = load_settings().get('sync', {})

        rows = [
            ('IP address',  info['ip']),
            ('Hostname',    info['hostname'] + '.local'),
            ('WiFi',        info['ssid']),
            ('Sync method', cfg.get('method', 'not set')),
            ('Sync target', cfg.get('host', cfg.get('url', 'not set'))),
        ]
        y = 38
        for label, value in rows:
            draw.text((12, y),    label,
                      font=load_font(11), fill=COL_GRAY)
            draw.text((12, y+16), value,
                      font=load_font(14), fill=COL_WHITE)
            draw.line([0, y+34, W, y+34], fill=(50,50,50), width=1)
            y += 38

        self._commit(img)

    def _render_sync(self):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        back = draw_header(draw, 'Sync settings')

        cfg    = load_settings().get('sync', {})
        method = cfg.get('method', 'rsync')
        target = cfg.get('host', cfg.get('url', ''))

        font   = load_font(14)
        font_s = load_font(12)

        draw.text((12, 40), 'Upload method:', font=font_s, fill=COL_GRAY)

        rc = COL_GREEN if method == 'rsync' else (60,60,60)
        draw.rectangle([12, 56, 220, 92], fill=rc)
        draw.text((116, 74), 'rsync (SSH)',
                  font=font, fill=COL_WHITE, anchor='mm')

        hc = COL_GREEN if method == 'http' else (60,60,60)
        draw.rectangle([228, 56, 464, 92], fill=hc)
        draw.text((346, 74), 'HTTP POST',
                  font=font, fill=COL_WHITE, anchor='mm')

        draw.text((12, 102), 'Target (host or URL):',
                  font=font_s, fill=COL_GRAY)
        draw.rectangle([12, 118, W-12, 158], fill=COL_DARK)
        draw.rectangle([12, 118, W-12, 158],
                       outline=(100,100,100), width=1)
        draw.text((20, 138), target or 'tap to set',
                  font=font, fill=COL_WHITE, anchor='lm')
        draw.text((W//2, 176), 'Tap target field to edit',
                  font=font_s, fill=COL_GRAY, anchor='mm')

        self.menu_rects = {
            'back':   back,
            'rsync':  (12,  56, 220,  92),
            'http':   (228, 56, 464,  92),
            'target': (12, 118, W-12, 158),
        }
        self._commit(img)

    def _render_camera(self):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        back = draw_header(draw, 'Camera module')

        settings = load_settings()
        cam_cfg  = settings.get('camera', {})
        cur_mod  = cam_cfg.get('module', 'v1')
        cur_res  = cam_cfg.get('capture_resolution', '1296x972')
        cur_rot  = cam_cfg.get('rotation', 0)

        font   = load_font(13)
        font_s = load_font(11)
        self.menu_rects = {'back': back}

        # Module buttons
        draw.text((12, 36), 'Module:', font=font_s, fill=COL_GRAY)
        x = 12
        for key in self.camera_modules:
            bw  = 88
            col = COL_GREEN if key == cur_mod else (60,60,60)
            draw.rectangle([x, 50, x+bw, 78], fill=col)
            draw.text((x+bw//2, 64), key.upper(),
                      font=font_s, fill=COL_WHITE, anchor='mm')
            self.menu_rects[f'mod_{key}'] = (x, 50, x+bw, 78)
            x += bw + 4

        # Resolution
        mod_info = self.camera_modules.get(cur_mod, {})
        modes    = mod_info.get('modes', [])
        draw.text((12, 86), 'Resolution:', font=font_s, fill=COL_GRAY)
        y = 100
        for label, mw, mh in modes:
            res_str = f'{mw}x{mh}'
            sel     = cur_res == res_str
            col     = COL_SEL if sel else COL_DARK
            draw.rectangle([12, y, W-12, y+28], fill=col)
            draw.line([12, y+28, W-12, y+28], fill=(60,60,60), width=1)
            draw.text((20, y+14), label,
                      font=font, fill=COL_WHITE, anchor='lm')
            self.menu_rects[f'res_{res_str}'] = (12, y, W-12, y+28)
            y += 28

        # Rotation
        draw.text((12, y+6), 'Rotation:',
                  font=font_s, fill=COL_GRAY)
        rx = 100
        for rot in [0, 90, 180, 270]:
            col = COL_GREEN if rot == cur_rot else (60,60,60)
            draw.rectangle([rx, y+2, rx+60, y+26], fill=col)
            draw.text((rx+30, y+14), f'{rot}\u00b0',
                      font=font_s, fill=COL_WHITE, anchor='mm')
            self.menu_rects[f'rot_{rot}'] = (rx, y+2, rx+60, y+26)
            rx += 66

        self._commit(img)

    # ── Touch handler ────────────────────────────────────
    def handle_touch(self, pt):
        """Returns 'close', 'calibrate', 'quit', or None."""
        x, y = pt

        def hit(rect):
            return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

        if self.state == 'menu':
            for label, rect in self.menu_rects.items():
                if hit(rect):
                    if label == 'back':
                        return 'close'
                    elif label == 'WiFi':
                        self._start_scan()
                    elif label == 'IP / status':
                        self.state = 'ip'
                        self._render_ip()
                    elif label == 'Sync':
                        self.state = 'sync'
                        self._render_sync()
                    elif label == 'Camera':
                        self.state = 'camera'
                        self._render_camera()
                    elif label == 'Calibrate':
                        return 'calibrate'
                    elif label == 'Quit app':
                        return 'quit'

        elif self.state == 'wifi_list':
            for key, rect in self.net_rects.items():
                if hit(rect):
                    if key == 'back':
                        self.state = 'menu'
                        self._render_menu()
                    else:
                        self.selected = key
                        self.typed    = ''
                        self.state    = 'wifi_pw'
                        self._render_wifi_pw()

        elif self.state == 'wifi_pw':
            for key, rect in self.kb_hits.items():
                if hit(rect):
                    if key == 'ok':
                        if self.selected == '__sync_target__':
                            self._save_sync_target(self.typed)
                        else:
                            self._do_connect(self.selected, self.typed)
                    elif key == 'del':
                        self.typed = self.typed[:-1]
                        self._render_wifi_pw()
                    elif key == 'space':
                        self.typed += ' '
                        self._render_wifi_pw()
                    else:
                        self.typed += key
                        self._render_wifi_pw()

        elif self.state == 'ip':
            if hit(self.menu_rects.get('back', (0,0,0,0))):
                self.state = 'menu'
                self._render_menu()

        elif self.state == 'sync':
            r = self.menu_rects
            if hit(r.get('back',   (0,0,0,0))):
                self.state = 'menu'; self._render_menu()
            elif hit(r.get('rsync', (0,0,0,0))):
                self._set_sync_method('rsync')
            elif hit(r.get('http',  (0,0,0,0))):
                self._set_sync_method('http')
            elif hit(r.get('target',(0,0,0,0))):
                self.selected = '__sync_target__'
                self.typed    = ''
                self.state    = 'wifi_pw'
                self._render_wifi_pw()

        elif self.state == 'camera':
            for key, rect in self.menu_rects.items():
                if hit(rect):
                    if key == 'back':
                        self.state = 'menu'
                        self._render_menu()
                    elif key.startswith('mod_'):
                        mod   = key[4:]
                        modes = self.camera_modules.get(
                            mod, {}).get('modes', [])
                        def_res = (f'{modes[0][1]}x{modes[0][2]}'
                                   if modes else '1296x972')
                        save_settings({'camera': {
                            'module': mod,
                            'capture_resolution': def_res}})
                        self._render_camera()
                    elif key.startswith('res_'):
                        save_settings({'camera': {
                            'capture_resolution': key[4:]}})
                        self._render_camera()
                    elif key.startswith('rot_'):
                        save_settings({'camera': {
                            'rotation': int(key[4:])}})
                        self._render_camera()

        return None

    # ── Actions ──────────────────────────────────────────
    def _start_scan(self):
        self.state    = 'wifi_list'
        self.networks = []
        self._render_wifi_list(scanning=True)
        def _scan():
            self.networks = scan_wifi()
            self._render_wifi_list(scanning=False)
        threading.Thread(target=_scan, daemon=True).start()

    def _do_connect(self, ssid, password):
        img  = Image.new('RGB', (W, H), COL_BG)
        draw = ImageDraw.Draw(img)
        draw.text((W//2, H//2-10), f'Connecting to {ssid}',
                  font=load_font(15), fill=COL_WHITE, anchor='mm')
        self._commit(img)

        def _connect():
            ok, msg = connect_wifi(ssid, password)
            img2  = Image.new('RGB', (W, H), COL_BG)
            draw2 = ImageDraw.Draw(img2)
            col   = COL_GREEN if ok else COL_RED
            icon  = '\u2713' if ok else '\u2717'
            draw2.text((W//2, H//2-10), f'{icon}  {msg}',
                       font=load_font(17), fill=col, anchor='mm')
            if ok:
                time.sleep(1)
                info = get_ip_info()
                draw2.text((W//2, H//2+26), info['ip'],
                           font=load_font(15), fill=COL_GRAY, anchor='mm')
            self._commit(img2)
            time.sleep(2)
            self.state = 'menu'
            self._render_menu()

        threading.Thread(target=_connect, daemon=True).start()

    def _set_sync_method(self, method):
        save_settings({'sync': {'method': method}})
        self._render_sync()

    def _save_sync_target(self, target):
        method = load_settings().get('sync', {}).get('method', 'rsync')
        key    = 'host' if method == 'rsync' else 'url'
        save_settings({'sync': {key: target}})
        self.state = 'sync'
        self._render_sync()


if __name__ == '__main__':
    print('IP info:', get_ip_info())
    print('Scanning WiFi...')
    nets = scan_wifi()
    print('Networks:', [n['ssid'] for n in nets])
