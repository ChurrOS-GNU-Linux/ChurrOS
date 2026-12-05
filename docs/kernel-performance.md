# Medición de rendimiento del kernel en ChurrOS

Esta guía sirve para comparar kernels en **hardware físico** sin asumir que un número de configuración equivale a una mejora. ChurrOS instala `linux-cachyos` en sus perfiles x86_64; `linux-churrosvyper` existe como receta alternativa y no es el kernel predeterminado. No se debe sustituir el kernel incluido en la ISO basándose solo en el nombre, el planificador o una prueba en QEMU.

## Antes de medir

1. Verifica que ambos candidatos tengan una versión actual, paquetes firmados y mantenidos, y sus headers correspondientes si se necesitan módulos externos. Comprueba la versión instalada con `pacman -Qi linux-cachyos linux-churrosvyper` y el kernel realmente arrancado con `uname -r`. La receta de Vyper por sí sola no demuestra que el paquete publicado esté actualizado ni que el sistema lo arranque.
2. Instala y arranca cada kernel en el mismo equipo antes de comparar. Comprueba que el arranque, gráficos, Wi-Fi, audio, suspensión, reanudación y módulos necesarios funcionen. Conserva un medio de rescate arrancable; en Btrfs, confirma además que hay un snapshot recuperable antes de cambiar paquetes.
3. No uses QEMU para sacar conclusiones de latencia o consumo: el planificador del host y la emulación distorsionan esos resultados. Una prueba virtual puede detectar fallos de arranque, no establecer qué kernel rinde mejor en hardware.

## Mantén constantes las condiciones

- Mismo equipo, firmware, edición, versiones de usuariospace, aplicaciones, periféricos, conexión y configuración de energía.
- Mismos parámetros de kernel (`cat /proc/cmdline`), gobernador de CPU, plan de energía, estado de carga y temperatura inicial. No compares una ejecución en batería con otra conectada.
- Desactiva actualizaciones y tareas de fondo durante la medición; no cambies overclock, undervolt, BIOS ni configuración entre candidatos.
- Alterna el orden de los kernels y recoge **al menos cinco ejecuciones válidas por kernel**, después de un arranque limpio. Anota temperatura ambiente y del equipo; repite una ejecución si hubo thermal throttling, una actualización o actividad ajena.
- Usa la mediana para throughput/tiempos y la mediana y p95/p99 para latencias. Conserva también la variación entre ejecuciones, no solo el mejor resultado.

Registra junto a cada ejecución:

```text
fecha y equipo | edición y SHA de la ISO | kernel de uname -r
cmdline | gobernador/perfil | energía AC/batería | temperatura inicial
prueba, versión y opciones | resultado | temperatura final | incidencias
```

## Conjunto mínimo de pruebas

Para cada arranque registra primero el entorno exacto y el tiempo de arranque de systemd:

```bash
uname -a
cat /proc/cmdline
lscpu
free -h
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo 'gobernador no disponible'
systemd-analyze time
```

Si el gobernador no existe, anótalo como «no disponible»; no lo sustituyas silenciosamente por un valor supuesto.

- **Throughput de CPU:** instala `stress-ng` desde el repositorio oficial de la distribución si no está instalado y ejecuta la misma carga y duración en ambos kernels. Ejemplo: `stress-ng --cpu 0 --timeout 180s --metrics-brief`. Anota las operaciones y la temperatura; detén la prueba si el equipo supera sus límites térmicos.
- **Latencia de planificación:** con `rt-tests`, ejecuta `cyclictest` con las mismas opciones en ambos kernels, por ejemplo `cyclictest --duration=180s --interval=1000 --quiet`. Conserva máximos y distribución de latencias. No eleves la prioridad a tiempo real para «mejorar» el resultado ni ocultes los valores atípicos.
- **Uso interactivo y suspensión:** prueba en cada kernel las mismas tareas reales del usuario (abrir sesión, cambiar ventanas, vídeo/audio, Wi-Fi, suspender y reanudar) y anota fallos observables. No conviertas impresiones subjetivas en porcentajes de rendimiento.

Los comandos de prueba son cargas controladas, no una certificación de estabilidad. No ejecutes benchmarks durante una actualización, sobre datos importantes o si la refrigeración falla.

## Cómo decidir

Una diferencia pequeña que no supera la dispersión entre ejecuciones no demuestra una mejora. Exige una ganancia repetible en el caso de uso buscado **sin regresiones** de arranque, estabilidad, compatibilidad de hardware, consumo, suspensión ni seguridad. Publica hardware, versiones, opciones, resultados completos y limitaciones; no extrapoles el resultado de un solo modelo a todos los equipos.

Hasta tener esa medición en más de un equipo representativo, se conserva `linux-cachyos` como kernel predeterminado y no se anuncia que ChurrOSvyper sea «más rápido». La receta, configuración y un paquete precompilado no sustituyen la prueba de arranque, la prueba de hardware ni este protocolo.
