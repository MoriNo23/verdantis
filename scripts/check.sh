#!/usr/bin/env bash
# Verificación en un comando: suite + contrato D-Bus + render offscreen.
#
# `--fast` (lo que corre el pre-push) ejecuta solo la suite: no depende de la
# sesión ni del daemon. El contrato D-Bus y el render sí necesitan el servicio
# vivo, así que se OMITEN cuando no lo está: nunca se dan por buenos.
#
# Uso:
#   bash scripts/check.sh          # todo lo que la sesión permita
#   bash scripts/check.sh --fast   # solo pytest (~4 s)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$REPO/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "falta .venv/bin/python: corré ./install.sh" >&2
  exit 1
fi

cd "$REPO"
echo "==> suite"
"$PY" -m pytest tests/ -q

if [ "${1:-}" = "--fast" ]; then
  exit 0
fi

if ! systemctl --user is-active --quiet verdantis.service; then
  echo "==> contrato D-Bus + render: OMITIDOS (verdantis.service inactivo)"
  exit 0
fi

echo "==> contrato D-Bus"
"$PY" scripts/dbus_check.py
echo "==> render"
bash scripts/visual_check.sh
echo "OK"
