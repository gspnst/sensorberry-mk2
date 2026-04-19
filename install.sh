#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# install.sh — Proximity Monitor Mk2 setup for Raspberry Pi 3B+
# Run as root: sudo bash install.sh
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

INSTALL_DIR="/opt/proximity-monitor"
SERVICE_FILE="/etc/systemd/system/proximity-monitor.service"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "═══════════════════════════════════════"
echo "  PROXIMITY MONITOR Mk2 — INSTALLER"
echo "═══════════════════════════════════════"

# ── 1. System packages ───────────────────────────────────────────────────────
echo "[1/8] Updating package lists…"
apt-get update -qq

echo "[2/8] Installing system dependencies…"
apt-get install -y -qq \
  python3 python3-pip python3-venv \
  bluez bluez-tools \
  libglib2.0-dev \
  net-tools wget

# ── 2. Enable + unblock Bluetooth ────────────────────────────────────────────
echo "[3/8] Configuring Bluetooth…"
systemctl enable bluetooth
systemctl start bluetooth
rfkill unblock bluetooth || true
hciconfig hci0 up 2>/dev/null || true

# Persist AutoEnable
sed -i 's/#AutoEnable=false/AutoEnable=true/' /etc/bluetooth/main.conf 2>/dev/null || true

# Persist rfkill unblock via udev
cat > /etc/udev/rules.d/90-rfkill.rules << 'EOF'
ACTION=="add", SUBSYSTEM=="rfkill", ATTR{type}=="bluetooth", ATTR{state}="1"
EOF

# ── 3. Copy application files ────────────────────────────────────────────────
echo "[4/8] Copying application to ${INSTALL_DIR}…"
mkdir -p "${INSTALL_DIR}/templates" "${INSTALL_DIR}/logs"
cp "${SCRIPT_DIR}/app.py"               "${INSTALL_DIR}/"
cp "${SCRIPT_DIR}/scanner.py"           "${INSTALL_DIR}/"
cp "${SCRIPT_DIR}/oui.py"              "${INSTALL_DIR}/"
cp "${SCRIPT_DIR}/requirements.txt"    "${INSTALL_DIR}/"
cp "${SCRIPT_DIR}/templates/index.html" "${INSTALL_DIR}/templates/"

# ── 4. Download OUI database ─────────────────────────────────────────────────
echo "[5/8] Downloading IEEE OUI database (~7MB)…"
wget -q --timeout=30 -O "${INSTALL_DIR}/oui.csv" \
  "https://standards-oui.ieee.org/oui/oui.csv" \
  && echo "     OUI database downloaded." \
  || echo "     WARNING: OUI download failed. Manufacturer lookup will be unavailable."

# ── 5. Python virtualenv ──────────────────────────────────────────────────────
echo "[6/8] Setting up Python virtual environment…"
python3 -m venv "${INSTALL_DIR}/venv"
"${INSTALL_DIR}/venv/bin/pip" install --quiet --upgrade pip
"${INSTALL_DIR}/venv/bin/pip" install --quiet -r "${INSTALL_DIR}/requirements.txt"

# ── 6. Install systemd service ────────────────────────────────────────────────
echo "[7/8] Installing systemd service…"
cat > "${SERVICE_FILE}" << EOF
[Unit]
Description=Proximity Monitor Mk2
After=network.target bluetooth.target
Wants=bluetooth.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
ExecStartPre=/usr/bin/hciconfig hci0 up
ExecStart=${INSTALL_DIR}/venv/bin/python app.py
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal
AmbientCapabilities=CAP_NET_RAW CAP_NET_ADMIN
CapabilityBoundingSet=CAP_NET_RAW CAP_NET_ADMIN

[Install]
WantedBy=multi-user.target
EOF

echo "[8/8] Starting service…"
systemctl daemon-reload
systemctl enable proximity-monitor
systemctl restart proximity-monitor

# ── Done ─────────────────────────────────────────────────────────────────────
sleep 2
echo ""
echo "═══════════════════════════════════════"
echo "  INSTALLATION COMPLETE"
echo "═══════════════════════════════════════"
echo ""
echo "  Dashboard: http://$(hostname -I | awk '{print $1}'):5000"
echo ""
echo "  Service commands:"
echo "    sudo systemctl status proximity-monitor"
echo "    sudo journalctl -u proximity-monitor -f"
echo ""
