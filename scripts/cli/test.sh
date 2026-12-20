#!/usr/bin/env bash
#
# Batería de pruebas de ChurrOS por capas (docs/testing.md).
#
#   ./churros test                  capa estática: ./churros check (incluye tests/static)
#   ./churros test --container      tests/container en el contenedor Arch (pacman, niri validate)
#   ./churros test --rust           ./churros rust (build, test y clippy del workspace)
#   ./churros test --gui            apps GTK en Broadway, en el contenedor: los tests de widgets del
#                                   tour (test-tour.py) y el arranque de cada app (test-gui-smoke.py)
#   ./churros test --iso [ISO]      auditoría del contenido de una ISO ya construida
#   ./churros test --boot [ISO]     arranque de la ISO en QEMU y comprobaciones en la sesión Live
#   ./churros test --install [ISO]  instalación completa con Calamares en QEMU y primer arranque del disco
#   ./churros test --upgrade [ISO]  instala una ISO anterior (por defecto la 1.6 publicada) y la
#                                   actualiza con el bundle del repositorio (build-churros-release.sh)
#   ./churros test --mutations      autoprueba: cada regresión sembrada tiene que hacer fallar la batería
#                                   (con --container, las de tests/container dentro del contenedor)
#
# Sin ISO explícita, --iso, --boot e --install usan la más reciente de out/, y --upgrade
# descarga la UPGRADE_FROM publicada en out/anteriores/ (suma de su release de GitHub). Las capas se
# pueden combinar (./churros test --iso --boot). CHURROS_STRICT=1 (o CI=true)
# convierte una herramienta que falta en un fallo en vez de un aviso.
set -euo pipefail

cd "$(dirname "$0")/../.."

# shellcheck source=scripts/lib/host.sh
source scripts/lib/host.sh

RUN_STATIC=1
RUN_CONTAINER=0
RUN_RUST=0
RUN_GUI=0
RUN_ISO=0
RUN_BOOT=0
RUN_INSTALL=0
RUN_UPGRADE=0
UPGRADE_ISO=""
# Versión publicada desde la que se prueba la actualización (#429).
UPGRADE_FROM=1.6
RUN_MUTATIONS=0
ISO=""
BOOT_ARGS=()
INSTALL_ARGS=()

show_help() {
    sed -n '3,21p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --container) RUN_CONTAINER=1; RUN_STATIC=0 ;;
        --rust) RUN_RUST=1; RUN_STATIC=0 ;;
        --gui) RUN_GUI=1; RUN_STATIC=0 ;;
        --upgrade)
            RUN_UPGRADE=1
            RUN_STATIC=0
            if [ -n "${2-}" ] && [[ "$2" != --* ]]; then
                UPGRADE_ISO="$2"
                shift
            fi
            ;;
        --iso|--boot|--install)
            case "$1" in
                --iso) RUN_ISO=1 ;;
                --boot) RUN_BOOT=1 ;;
                --install) RUN_INSTALL=1 ;;
            esac
            RUN_STATIC=0
            if [ -n "${2-}" ] && [[ "$2" != --* ]]; then
                ISO="$2"
                shift
            fi
            ;;
        --edition|--timeout|--artifacts|--firmware)
            [ -n "${2-}" ] || { echo "Error: $1 necesita un valor" >&2; exit 1; }
            BOOT_ARGS+=("$1" "$2")
            case "$1" in --timeout|--artifacts) INSTALL_ARGS+=("$1" "$2") ;; esac
            shift
            ;;
        --mutations) RUN_MUTATIONS=1; RUN_STATIC=0 ;;
        --static) RUN_STATIC=1 ;;
        -h|--help) show_help; exit 0 ;;
        *)
            echo "Error: opción desconocida '$1'" >&2
            show_help >&2
            exit 1
            ;;
    esac
    shift
done

latest_iso() {
    find out -maxdepth 1 -name '*.iso' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -n1 | cut -d' ' -f2-
}

if [ "$RUN_ISO" -eq 1 ] || [ "$RUN_BOOT" -eq 1 ] || [ "$RUN_INSTALL" -eq 1 ]; then
    [ -n "$ISO" ] || ISO="$(latest_iso)"
    if [ -z "$ISO" ] || [ ! -f "$ISO" ]; then
        echo "Error: no hay ISO. Construye una con ./churros build o pasa la ruta: ./churros test --iso out/X.iso" >&2
        exit 1
    fi
fi

status=0

# El contenedor no hereda CI=true del runner: el modo estricto (una
# herramienta que falta o una prueba saltada es un fallo) entra explícito.
strict="${CHURROS_STRICT:-}"
[ "${CI:-}" = true ] && strict=1

if [ "$RUN_STATIC" -eq 1 ]; then
    bash scripts/cli/check.sh || status=1
fi

if [ "$RUN_CONTAINER" -eq 1 ]; then
    CONTAINER_CMD=(python3 -m unittest discover -s tests/container -t . -v)
    if [ "$RUN_MUTATIONS" -eq 1 ]; then
        CONTAINER_CMD=(python3 tests/mutations/run_mutations.py --container)
        RUN_MUTATIONS=0
    fi
    if churros_in_container; then
        "${CONTAINER_CMD[@]}" || status=1
    else
        # shellcheck source=scripts/lib/container.sh
        source scripts/lib/container.sh
        container_engine_init
        container_ensure_image
        container_run --upgrade -e "CHURROS_STRICT=$strict" -- \
            "${CONTAINER_CMD[@]}" || status=1
    fi
fi

if [ "$RUN_RUST" -eq 1 ]; then
    bash scripts/cli/rust.sh || status=1
fi

# Como los pasos de Broadway de rust.yml: gtk4-broadwayd y el GTK/libadwaita
# que piden gtk4-rs y libadwaita-rs están en el contenedor. Una prueba que
# falla no impide que corra la otra.
if [ "$RUN_GUI" -eq 1 ]; then
    if churros_in_container; then
        python3 scripts/test-tour.py || status=1
        python3 scripts/test-gui-smoke.py || status=1
    else
        # shellcheck source=scripts/lib/container.sh
        source scripts/lib/container.sh
        container_engine_init
        container_ensure_image
        container_run -e "CHURROS_STRICT=$strict" -- python3 scripts/test-tour.py || status=1
        container_run -e "CHURROS_STRICT=$strict" -- python3 scripts/test-gui-smoke.py || status=1
    fi
fi

if [ "$RUN_ISO" -eq 1 ]; then
    python3 tests/iso/check_iso.py "$ISO" || status=1
fi

if [ "$RUN_BOOT" -eq 1 ]; then
    python3 tests/vm/boot_smoke.py "$ISO" ${BOOT_ARGS[@]+"${BOOT_ARGS[@]}"} || status=1
fi

if [ "$RUN_INSTALL" -eq 1 ]; then
    python3 tests/vm/install_e2e.py "$ISO" ${INSTALL_ARGS[@]+"${INSTALL_ARGS[@]}"} || status=1
fi

# Actualización (#429): la ISO anterior, como la descarga la gente y comprobada
# con la suma adjunta a su release de GitHub (otro canal que el servidor de
# descargas); y el bundle del repositorio, construido como en una release pero
# firmado con una clave desechable y fuera de release/ (que guarda lo publicado).
if [ "$RUN_UPGRADE" -eq 1 ]; then
    fetch_previous_iso() {
        local name="ChurrOS-$UPGRADE_FROM-niri-x86_64.iso" dir=out/anteriores
        mkdir -p "$dir"
        if [ ! -f "$dir/$name" ]; then
            echo "==> Descargando $name..." >&2
            curl -fL --retry 5 --retry-all-errors -o "$dir/$name.part" "https://download.churroslinux.org/$name" >&2
            mv "$dir/$name.part" "$dir/$name"
        fi
        curl -fsSL --retry 3 -o "$dir/SHA256SUMS-$UPGRADE_FROM" \
            "https://github.com/ChurrOS-GNU-Linux/ChurrOS/releases/download/v$UPGRADE_FROM/SHA256SUMS-$UPGRADE_FROM"
        if ! (cd "$dir" && grep -F "  $name" "SHA256SUMS-$UPGRADE_FROM" | sha256sum -c --quiet - >&2); then
            rm -f "$dir/$name"
            echo "Error: $name no coincide con SHA256SUMS-$UPGRADE_FROM de la release v$UPGRADE_FROM" >&2
            return 1
        fi
        printf '%s\n' "$dir/$name"
    }

    # La clave desechable se genera en el contenedor, como el bundle: minisign
    # no tiene por qué estar en el equipo. -E: desde minisign 2.0, -G crea
    # claves SLH-DSA y el minisign 0.12 de la versión instalada las rechaza
    # («Unsupported signature algorithm»); la clave oficial también es Ed25519.
    build_test_bundle() {
        local ota=out/ota-e2e
        rm -rf "$ota"
        mkdir -p "$ota/clave"
        if churros_in_container; then
            minisign -G -E -W -f -p "$ota/clave/e2e.pub" -s "$ota/clave/e2e.key" >/dev/null
            CHURROS_RELEASE_SECRET_KEY="$ota/clave/e2e.key" CHURROS_RELEASE_OUT="$PWD/$ota" \
                bash scripts/build-churros-release.sh x86_64
        else
            # shellcheck source=scripts/lib/container.sh
            source scripts/lib/container.sh
            container_engine_init
            container_ensure_image
            container_run -- minisign -G -E -W -f -p "$ota/clave/e2e.pub" -s "$ota/clave/e2e.key" >/dev/null
            container_run -e "CHURROS_RELEASE_SECRET_KEY=$ota/clave/e2e.key" \
                -e "CHURROS_RELEASE_OUT=/churros/$ota" -- bash scripts/build-churros-release.sh x86_64
        fi
    }

    if [ -z "$UPGRADE_ISO" ]; then
        UPGRADE_ISO="$(fetch_previous_iso)" || status=1
    fi
    if [ -n "$UPGRADE_ISO" ]; then
        if build_test_bundle; then
            python3 tests/vm/install_e2e.py "$UPGRADE_ISO" --upgrade out/ota-e2e \
                ${INSTALL_ARGS[@]+"${INSTALL_ARGS[@]}"} || status=1
        else
            echo "Error: no se pudo construir el bundle de la prueba" >&2
            status=1
        fi
    fi
fi

if [ "$RUN_MUTATIONS" -eq 1 ]; then
    python3 tests/mutations/run_mutations.py || status=1
fi

exit "$status"
