#!/usr/bin/env python3
"""
Shared touch device auto-detection for FabLab Camera.
Import this in camera.py, calibrate.py, settings_screen.py.
"""

import glob
import os


def find_touch_device():
    """
    Find the ADS7846 touchscreen event device automatically.
    Searches /sys/class/input for a device named 'ADS7846 Touchscreen'.
    Falls back to /dev/input/event0 if not found.
    """
    try:
        for name_path in sorted(
                glob.glob('/sys/class/input/event*/device/name')):
            try:
                with open(name_path) as f:
                    if 'ADS7846' in f.read():
                        event = os.path.basename(
                            os.path.dirname(os.path.dirname(name_path)))
                        device = f'/dev/input/{event}'
                        print(f'[touch] Found device: {device}')
                        return device
            except:
                continue
    except Exception as e:
        print(f'[touch] Auto-detect error: {e}')

    print('[touch] ADS7846 not found, falling back to /dev/input/event0')
    return '/dev/input/event0'


if __name__ == '__main__':
    print('Touch device:', find_touch_device())
