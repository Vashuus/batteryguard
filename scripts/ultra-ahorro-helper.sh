#!/usr/bin/env bash
# Instalador del helper Ultra Ahorro (Rescate) para Guardia de Energía.
# Ejecutar como root:
#   sudo ./scripts/ultra-ahorro-helper.sh install
#
# Esto copia el helper a /usr/local/sbin/ultra-ahorro y la regla sudoers
# a /etc/sudoers.d/guardia-energia.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/ultra-ahorro"
DEST="/usr/local/sbin/ultra-ahorro"
SRC_SUDOERS="$SCRIPT_DIR/ultra-ahorro.sudoers"
DEST_SUDOERS="/etc/sudoers.d/guardia-energia"

case "${1:-install}" in
  install)
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
      echo "Ejecuta como root: sudo $0 install" >&2
      exit 1
    fi
    install -o root -g root -m 0755 "$SRC" "$DEST"
    visudo -cf "$SRC_SUDOERS"
    install -o root -g root -m 0440 "$SRC_SUDOERS" "$DEST_SUDOERS"
    echo "Instalado: $DEST y $DEST_SUDOERS"
    echo "Prueba: sudo $DEST status"
    ;;
  uninstall)
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
      echo "Ejecuta como root: sudo $0 uninstall" >&2
      exit 1
    fi
    rm -f "$DEST" "$DEST_SUDOERS"
    echo "Eliminado: $DEST y $DEST_SUDOERS"
    ;;
  *)
    echo "Uso: $0 {install|uninstall}" >&2
    exit 2
    ;;
esac
