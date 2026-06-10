# FabLab Camera System

A portable, standalone photo camera built on a Raspberry Pi 3B+ with a 3.5" touchscreen LCD. Designed for FabLab environments — easy to operate, no desktop required, photos sync automatically to a server or Mac for display on a kiosk screen.

---

## Hardware

| Component | Details |
|---|---|
| Computer | Raspberry Pi 3B+ |
| Display | 3.5" SPI LCD (fb_ili9486, 480×320, ADS7846 touch) |
| Camera | Raspberry Pi Camera Module v1.3 or v2.1 (OV5647 / IMX219) |
| Power button | Momentary switch — GPIO12 (Pin 32) → GND (Pin 34) |
| Shutter button | Momentary switch — GPIO16 (Pin 36) → GND (Pin 34) |
| Power supply | 5V powerbank via USB |

**Button wiring:**
```
Pin 32 (GPIO12) ── power button ──┐
Pin 34 (GND)    ──────────────────┤ shared GND
Pin 36 (GPIO16) ── shutter button─┘
```

> Note: GPIO12 does not support wake-from-halt. After a clean shutdown, reconnect power to restart.

---

## Software

| File | Purpose |
|---|---|
| `camera.py` | Main application — preview, capture, confirm, sync |
| `calibrate.py` | Touchscreen calibration utility |
| `settings_screen.py` | In-app settings menu (WiFi, sync, camera, calibration) |
| `sync.py` | Photo upload — rsync over SSH or HTTP POST |
| `find_touch.py` | Auto-detects ADS7846 touch device path |
| `settings.json` | All configuration (touch calibration, camera, sync) |

---

## OS and Dependencies

**OS:** Raspberry Pi OS Bullseye (oldstable, 64-bit)
Use the vendor-provided image for your LCD display — standard Bullseye often lacks the SPI framebuffer driver.

**Required packages:**
```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y python3-pip python3-picamera python3-numpy \
    python3-pil git rsync
sudo pip3 install pygame --upgrade
sudo pip3 install requests
```

**Enable legacy camera** (required for `picamera` on Bullseye):
```bash
sudo raspi-config
# Interface Options → Legacy Camera → Enable
```

**Verify camera detected:**
```bash
vcgencmd get_camera
# should return: supported=1 detected=1
```

---

## Installation

```bash
# Clone or copy files to Pi
mkdir -p /home/pi/photos
cp *.py /home/pi/
cp settings.json /home/pi/

# Set up sudoers for WiFi config and shutdown
sudo visudo -f /etc/sudoers.d/fabcam
```

Add these lines:
```
pi ALL=(ALL) NOPASSWD: /usr/bin/nmcli dev wifi connect *
pi ALL=(ALL) NOPASSWD: /usr/bin/nmcli dev wifi list *
pi ALL=(ALL) NOPASSWD: /sbin/iwlist *
pi ALL=(ALL) NOPASSWD: /sbin/shutdown *
```

**Boot to console** (no desktop, prevents framebuffer conflicts):
```bash
sudo systemctl set-default multi-user.target
sudo reboot
```

**Create systemd service** for autostart:
```bash
sudo nano /etc/systemd/system/fabcam.service
```

```ini
[Unit]
Description=FabLab Camera App
After=local-fs.target sysinit.target
DefaultDependencies=no

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi
ExecStartPre=/bin/sleep 3
ExecStart=/usr/bin/python3 /home/pi/camera.py
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable fabcam
sudo systemctl start fabcam
```

---

## First-time Setup

### 1. Touch calibration

Run from terminal (stop service first):
```bash
sudo systemctl stop fabcam
python3 /home/pi/calibrate.py
```

Touch each crosshair as prompted. Results saved to `settings.json`.

Or from the app: tap the **⚙ gear icon** → **Calibrate**.

### 2. WiFi configuration

Tap **⚙** → **WiFi** → select network → enter password.

Or edit directly:
```bash
sudo nmcli dev wifi connect "YourSSID" password "yourpassword"
```

### 3. Sync configuration

Edit `settings.json`:
```json
"sync": {
    "method": "rsync",
    "host": "user@hostname.local",
    "remote_path": "/path/to/photos"
}
```

Set up passwordless SSH from Pi to server:
```bash
ssh-keygen -t rsa -b 2048
ssh-copy-id user@hostname.local
```

Test sync:
```bash
python3 /home/pi/sync.py --all
```

---

## Camera operation

| Action | Result |
|---|---|
| Tap shutter button (screen) | Capture full-res photo |
| Press GPIO16 shutter | Capture full-res photo |
| YES on confirm screen | Save photo + sync to server |
| NO on confirm screen | Discard photo |
| Tap ⚙ gear icon | Open settings menu |
| Hold GPIO12 power (2s) | Clean shutdown |

**Sync status dot** (top bar, next to gear):
- 🟡 Yellow = syncing
- 🟢 Green = sync OK
- 🔴 Red = sync error

---

## Camera modules

Supported modules (set `module` in `settings.json`):

| Key | Sensor | Max resolution |
|---|---|---|
| `v1` | OV5647 (Camera v1) | 2592×1944 |
| `v1_noir` | OV5647 NoIR | 2592×1944 |
| `v2` | IMX219 (Camera v2) | 3280×2464 |
| `v2_noir` | IMX219 NoIR | 3280×2464 |
| `hq` | IMX477 (HQ Camera) | 4056×3040 |

> Changing camera modules requires a full power cycle.
> Identify unknown modules: `raspistill -o /tmp/t.jpg -t 1000 && python3 -c "from PIL import Image; print(Image.open('/tmp/t.jpg').size)"`

---

## settings.json reference

```json
{
  "touch": {
    "x_min": 737,
    "x_max": 3450,
    "y_min": 523,
    "y_max": 3630,
    "x_inverted": true,
    "y_inverted": true,
    "axes_swapped": true
  },
  "camera": {
    "module": "v1",
    "capture_resolution": "1296x972",
    "rotation": 0,
    "quality": 90
  },
  "sync": {
    "method": "rsync",
    "host": "user@hostname.local",
    "remote_path": "/home/pi/photos"
  }
}
```

---

## Troubleshooting

**Camera not detected after module swap:**
Power cycle required — reboot is not enough.

**Touch not working:**
Run `python3 /home/pi/find_touch.py` to confirm device path, then recalibrate.

**Framebuffer conflict / background showing through:**
Ensure booted to console (`multi-user.target`), not desktop.

**`gpu_mem` error on camera open:**
Add `gpu_mem=128` and `start_x=1` to `/boot/config.txt`, reboot.

**Sync not working:**
Check SSH keys: `ssh user@hostname.local echo ok`
Check host in settings.json. Use `.local` hostname to avoid IP changes.

---

## Planned / next steps

- Server Pi with Flask + nginx for photo storage
- Auto-generated HTML gallery (watchdog + Jinja2)
- Kiosk display: Chromium fullscreen, auto-refresh
- Dashboard panels: photos, weather, quote of day, events
- Postiz social feed integration
- Modular `dashboard.json` config for panel layout
