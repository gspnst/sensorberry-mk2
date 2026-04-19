"""
scanner.py — Proximity device scanner for Raspberry Pi 3B+ (Mk2)
BLE via bleak (modern, async, gives RSSI + adv data).
Bluetooth Classic via hcitool scan subprocess.
WiFi probe sniffing disabled (BCM43438 driver limitation).
"""

import asyncio
import logging
import re
import subprocess
import threading
import time
from datetime import datetime
from typing import Callable, Optional

import oui

logger = logging.getLogger(__name__)

DEVICE_TIMEOUT    = 45   # seconds before a device is marked absent
BLE_SCAN_DURATION = 8.0  # seconds per BLE scan
BT_EVERY_N_CYCLES = 3    # run Classic scan every N cycles
LOOP_SLEEP        = 5    # seconds between cycles


class DeviceScanner:
    """
    Continuously scans for nearby Bluetooth Classic and BLE devices.
    Calls on_device_update(event_type, device) for every state change.
    event_type: 'appeared' | 'updated' | 'disappeared'
    """

    def __init__(self, on_device_update: Callable[[str, dict], None]):
        self.on_device_update = on_device_update
        self.active_devices: dict = {}
        self._lock  = threading.Lock()
        self._running = False

    # ── Device helpers ────────────────────────────────────────────────────────

    def _make_device(self, mac: str, name: str, dtype: str,
                     rssi: Optional[int], manufacturer: str) -> dict:
        now = datetime.now().isoformat()
        return {
            "mac":          mac,
            "name":         name or mac,
            "type":         dtype,
            "rssi":         rssi,
            "manufacturer": manufacturer,
            "first_seen":   now,
            "last_seen":    now,
            "status":       "present",
            "appearances":  1,
        }

    def update_device(self, mac: str, name: str, dtype: str,
                      rssi: Optional[int] = None,
                      manufacturer: Optional[str] = None) -> None:
        if manufacturer is None:
            manufacturer = oui.lookup(mac)

        with self._lock:
            if mac in self.active_devices:
                dev = self.active_devices[mac]
                prev_status   = dev["status"]
                dev["last_seen"]    = datetime.now().isoformat()
                dev["status"]       = "present"
                dev["manufacturer"] = manufacturer
                if name and name != mac:
                    dev["name"] = name
                if rssi is not None:
                    dev["rssi"] = rssi
                if prev_status == "absent":
                    dev["appearances"] += 1
                    self.on_device_update("appeared", dict(dev))
                else:
                    self.on_device_update("updated", dict(dev))
            else:
                dev = self._make_device(mac, name, dtype, rssi, manufacturer)
                self.active_devices[mac] = dev
                self.on_device_update("appeared", dict(dev))
                logger.info(f"[{dtype}] {name} ({mac}) — {manufacturer}")

    def _check_timeouts(self) -> None:
        with self._lock:
            now = datetime.now()
            for mac, dev in list(self.active_devices.items()):
                if dev["status"] == "present":
                    last = datetime.fromisoformat(dev["last_seen"])
                    if (now - last).total_seconds() > DEVICE_TIMEOUT:
                        dev["status"] = "absent"
                        self.on_device_update("disappeared", dict(dev))
                        logger.info(f"Left: {dev['name']} ({mac})")

    # ── BLE via bleak ─────────────────────────────────────────────────────────

    def _scan_ble(self) -> None:
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(self._scan_ble_async())
        except Exception as e:
            logger.error(f"BLE event loop error: {e}")
        finally:
            try:
                loop.close()
            except Exception:
                pass

    async def _scan_ble_async(self) -> None:
        try:
            from bleak import BleakScanner
            results = await BleakScanner.discover(
                timeout=BLE_SCAN_DURATION,
                return_adv=True
            )
            for address, (device, adv_data) in results.items():
                name = (
                    device.name
                    or (adv_data.local_name if adv_data.local_name else None)
                    or "BLE Device"
                )
                rssi = adv_data.rssi
                self.update_device(address.upper(), name, "ble", rssi)
        except ImportError:
            logger.error("bleak not installed — run: pip install bleak")
        except Exception as e:
            logger.error(f"BLE scan error: {e}")

    # ── Bluetooth Classic via hcitool ─────────────────────────────────────────

    def _scan_bluetooth_classic(self) -> None:
        try:
            result = subprocess.run(
                ["hcitool", "scan", "--flush"],
                capture_output=True, text=True, timeout=22
            )
            for line in result.stdout.strip().splitlines()[1:]:
                parts = line.strip().split("\t")
                if not parts:
                    continue
                mac  = parts[0].strip()
                name = parts[1].strip() if len(parts) > 1 else "BT Device"
                if re.match(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", mac):
                    self.update_device(mac.upper(), name, "bluetooth")
        except subprocess.TimeoutExpired:
            logger.warning("Bluetooth Classic scan timed out")
        except FileNotFoundError:
            logger.warning("hcitool not found — skipping Classic scan")
        except Exception as e:
            logger.error(f"Bluetooth Classic error: {e}")

    # ── Main loop ─────────────────────────────────────────────────────────────

    def run(self) -> None:
        self._running = True
        logger.info("Scanner started (BLE: bleak, Classic: hcitool)")
        cycle = 0
        while self._running:
            logger.debug(f"Cycle {cycle} — BLE scan…")
            self._scan_ble()

            if cycle % BT_EVERY_N_CYCLES == 0:
                logger.debug("Classic BT scan…")
                self._scan_bluetooth_classic()

            self._check_timeouts()
            cycle += 1
            time.sleep(LOOP_SLEEP)

    def stop(self) -> None:
        self._running = False

    def get_snapshot(self) -> list:
        with self._lock:
            return [dict(d) for d in self.active_devices.values()]
