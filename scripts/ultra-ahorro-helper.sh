#!/usr/bin/env bash
# Ultra Rescue helper installer for Energy Guardian.
# Run as root:
#   sudo ./scripts/ultra-ahorro-helper.sh install
#
# Build the helper as a regular user before running this installer with sudo:
#   cargo build --release --locked --manifest-path helper-rs/Cargo.toml
# The installer only validates and installs the binary and sudoers rule.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$SCRIPT_DIR/.."
SRC="$REPO_DIR/helper-rs/target/release/ultra-ahorro"
DEST="/usr/local/sbin/ultra-ahorro"
SRC_SUDOERS="$SCRIPT_DIR/ultra-ahorro.sudoers"
DEST_SUDOERS="/etc/sudoers.d/guardia-energia"

case "${1:-install}" in
  install)
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
      echo "Run as root: sudo $0 install" >&2
      exit 1
    fi
    if [[ ! -x "$SRC" ]]; then
      echo "Error: helper binary not found: $SRC" >&2
      echo "Build it without root: cargo build --release --locked --manifest-path helper-rs/Cargo.toml" >&2
      exit 1
    fi
    visudo -cf "$SRC_SUDOERS"
    if [[ -x "$DEST" ]] && ! "$DEST" off; then
      echo "Error: could not restore the existing helper state; installation cancelled." >&2
      exit 1
    fi
    install -o root -g root -m 0755 "$SRC" "$DEST"
    install -o root -g root -m 0440 "$SRC_SUDOERS" "$DEST_SUDOERS"
    echo "Installed: $DEST and $DEST_SUDOERS"
    echo "Check status with: $DEST status"
    ;;
  uninstall)
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
      echo "Run as root: sudo $0 uninstall" >&2
      exit 1
    fi
    if [[ -x "$DEST" ]] && ! "$DEST" off; then
      echo "Error: could not restore Ultra Rescue; the helper was not uninstalled." >&2
      exit 1
    fi
    rm -f "$DEST" "$DEST_SUDOERS"
    echo "Removed: $DEST and $DEST_SUDOERS"
    ;;
  *)
    echo "Usage: $0 {install|uninstall}" >&2
    exit 2
    ;;
esac
