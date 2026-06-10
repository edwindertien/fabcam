# FabLab Camera — Development Context

A log of significant issues encountered and resolved during development.
Useful for debugging, resuming work, or porting to a new Pi.

---

## Display pipeline

**Problem:** pygame 2.6.1 installed via pip lacks fbcon/kmsdrm support on this
vendor Bullseye image. Neither `/dev/dri/` nor fbcon are available.

**Solution:** Bypass pygame entirely. Use **Pillow → raw BGRA bytes → `/dev/fb0`**
directly. This is reliable on any Pi with an SPI framebuffer LCD.

```python
def write_fb(fb, img_rgb):
    fb.seek(0)
    fb.write(to_bgra(img_rgb))
    fb.flush()
```

**Framebuffer format:** 480×320, 32-bit BGRA (not RGB). Channel order must be
swapped: Blue←Red, Green←Green, Red←Blue, Alpha=255.

**Performance:** PIL channel split/merge for BGRA conversion costs ~10ms/frame.
Replace with numpy for ~2ms/frame:

```python
def to_bgra(img_rgb):
    arr  = np.array(img_rgb)
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[..., 0] = arr[..., 2]
    bgra[..., 1] = arr[..., 1]
    bgra[..., 2] = arr[..., 0]
    bgra[..., 3] = 255
    return bgra.tobytes()
```

**Framebuffer devices:** fb0 = LCD (480×320), fb1 = HDMI. Target fb0 for the app.

**Desktop bleedthrough:** LXDE desktop was running and repainting over fb0.
Fix: boot to console instead of desktop.
```bash
sudo systemctl set-default multi-user.target
```

---

## Touch input

**Problem:** ADS7846 touchscreen event device path changes depending on which
USB devices are plugged in (e.g. `/dev/input/event4` with keyboard attached,
`/dev/input/event0` without). Hardcoding the path breaks across reboots.

**Solution:** Auto-detect by reading `/sys/class/input/eventN/device/name`:

```python
def find_touch_device():
    for name_path in glob.glob('/sys/class/input/event*/device/name'):
        with open(name_path) as f:
            if 'ADS7846' in f.read():
                event = os.path.basename(
                    os.path.dirname(os.path.dirname(name_path)))
                return f'/dev/input/{event}'
    return '/dev/input/event0'
```

**Touch calibration axes:** This display has swapped and inverted axes:
- `axes_swapped: true` — raw X maps to screen Y and vice versa
- `x_inverted: true` — raw X increases right-to-left
- `y_inverted: true` — raw Y increases bottom-to-top

The calibration script auto-detects these from corner touches. When axes are
swapped, inversion detection must use the correct raw channel:

```python
if axes_swapped:
    left_raw_x  = raw_points[0][1]   # top-left raw Y → screen X
    right_raw_x = raw_points[1][1]   # top-right raw Y → screen X
    x_inverted  = left_raw_x > right_raw_x
```

**Exclusive device grab:** Without `EVIOCGRAB`, X11 also receives touch events
and moves the desktop cursor. Grab exclusively:

```python
EVIOCGRAB = 0x40044590
fcntl.ioctl(f, EVIOCGRAB, 1)
# ... read events ...
fcntl.ioctl(f, EVIOCGRAB, 0)
```

**Blocking read problem:** `f.read(16)` blocks until a touch event arrives,
preventing clean shutdown of the touch listener thread. Fix: use `select()`
with a pipe interrupt:

```python
_interrupt_r, _interrupt_w = os.pipe()

ready, _, _ = select.select([f, _interrupt_r], [], [], 1.0)
if _interrupt_r in ready:
    os.read(_interrupt_r, 1)   # drain pipe
    return None                # caller knows to stop
```

To unblock: `os.write(_interrupt_w, b'\x00')`

**Device busy during calibration:** The touch listener thread holds `EVIOCGRAB`
while `calibrate.py` subprocess tries to grab the same device → `[Errno 16]`.
Fix: stop the listener thread completely before launching calibration.

```python
def stop_touch_listener():
    touch_stop.set()
    interrupt_touch()   # unblock pending read
    time.sleep(0.3)     # wait for thread to exit
```

---

## Camera

**OV5647 warning:** `mmal: Cannot read camera info, keeping defaults for OV5647`
is harmless — firmware can't read EEPROM but uses built-in defaults. Ignore it.

**Camera module detection:** `vcgencmd get_camera` is the reliable check.
`dmesg` does not log sensor name for OV5647 (it does for IMX219/IMX477).
`i2cdetect` does not show camera sensors (they use CSI, not I2C bus).

Identify unknown module by max capture resolution:
- 2592×1944 → OV5647 (v1)
- 3280×2464 → IMX219 (v2)
- 4056×3040 → IMX477 (HQ)

**Module swap requires power cycle:** Not just reboot — full power off/on.
The MMAL/GPU layer detects the sensor at `picamera.PiCamera()` open time only.

**gpu_mem:** Must be ≥128MB for camera to work. Set in `/boot/config.txt`:
```
start_x=1
gpu_mem=128
```
Also ensure `camera_auto_detect=1` is NOT present (conflicts with legacy stack).

**Alpha stripping warning:**
```
PiCameraAlphaStripping: using alpha-stripping to convert to non-alpha format
```
Harmless. Occurs because we capture in RGB format via video port.

**Capture timing:** Original implementation captured at YES time, not shutter time.
Fixed: capture full-res photo at shutter press, store path, on YES confirm keep
it, on NO delete it. This ensures saved photo matches what user saw in preview.

---

## Settings screen

**Framebuffer conflict:** Camera capture loop writes frames at ~20fps.
When settings screen opens and also writes to fb0, they fight each other
causing flicker and sluggishness.

**Solution:** Settings screen runs as a **blocking call in the main thread**.
The capture loop is paused (blocking on `run_settings()`), settings owns
fb0 and the touch device exclusively, then returns when done.

```python
# In main capture loop:
if touch and point_in_rect(touch, GEAR_RECT):
    stop_touch_listener()           # release device grab
    result = run_settings(...)      # blocking — owns everything
    touch_thread = start_touch_listener()  # restart on return
```

**Settings menu overflow:** 7 items × 52px + header = 396px > 320px screen.
Fix: reduce item height to 40px, use compact fonts, move Back to header bar.
Layout: 32px header + 6 items × 40px = 272px — fits with 48px margin.

**Back button miss:** Back rendered at y=272–312 but touches landed at y=319.
Cause: calibration range slightly off at screen edges.
Fix: move Back to top-bar header (consistent with all sub-screens), removing
the bottom-edge problem entirely.

---

## Sync

**Boot sync spam:** `sync_all_pending()` was checking for empty host inside
the spawned thread, after already creating 31 threads. Fix: check config
before spawning any threads:

```python
cfg = load_settings().get('sync', {})
if not cfg.get('host', '').strip() and not cfg.get('url', '').strip():
    print('[sync] No target configured, skipping')
    if on_done: on_done(0)
    return
# only then spawn thread
```

**SSH setup for rsync:** Pi needs passwordless SSH to the server:
```bash
ssh-keygen -t rsa -b 2048
ssh-copy-id user@hostname.local
```

Use `.local` mDNS hostnames instead of IP addresses to survive DHCP changes.

---

## Autostart

**Service file:** `/etc/systemd/system/fabcam.service`

Key settings:
- `User=pi` — don't run as root
- `ExecStartPre=/bin/sleep 3` — wait for SPI devices to be ready
- `Restart=on-failure` — auto-restart on crash
- `DefaultDependencies=no` — start early in boot sequence

**Restart without reboot:**
```bash
sudo systemctl restart fabcam
# or stop for manual testing:
sudo systemctl stop fabcam
python3 /home/pi/camera.py
```

---

## GPIO

**Edge detection error on restart:** `Failed to add edge detection` occurs when
GPIO pins weren't cleaned up from a previous run. Fix: `GPIO.setwarnings(False)`
and wrap setup in try/except — app works without GPIO buttons.

**Power button:** GPIO12 (Pin 32), hold 2 seconds for clean shutdown.
Does NOT support wake-from-halt (that requires GPIO3). Reconnect power to restart.

**Shutter button:** GPIO16 (Pin 36), momentary press.
Implemented as synthetic touch event at shutter button centre coordinates.

---

## Known remaining issues / future work

- In-app calibration launch: touch device grab release timing is fragile.
  Workaround: stop service, run `calibrate.py` standalone.
- Camera module selection in settings menu not yet tested end-to-end
  with physical module swap.
- Server-side gallery, kiosk display, weather/quote widgets not yet built.
- WiFi on-screen keyboard lacks uppercase/special characters.
- No offline queue for failed syncs (photos stay local but aren't retried
  automatically on reconnect — only on next boot via `sync_all_pending`).
