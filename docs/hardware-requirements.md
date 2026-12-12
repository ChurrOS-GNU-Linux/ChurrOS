# Requisitos y compatibilidad comprobados

Esta tabla separa una prueba de **arranque en QEMU** de un requisito para una computadora real. ChurrOS no deduce compatibilidad física a partir de que una ISO compile, arranque en una VM o incluya un driver. No hay por ahora una matriz suficiente de equipos físicos para publicar recomendaciones universales de RAM, disco o GPU.

## Evidencia de QEMU

La referencia concreta de esta tabla es la nightly de ISO del **5 de diciembre de 2026**, run [#47518208587](https://github.com/ChurrOS-GNU-Linux/ChurrOS/actions/runs/47518208587), commit [`9cc070f75cf0bfe0c28bb098bdf1eb35a8f89497`](https://github.com/ChurrOS-GNU-Linux/ChurrOS/commit/9cc070f75cf0bfe0c28bb098bdf1eb35a8f89497), versión del repositorio **1.6**, ISO `ChurrOS-2026.12.04-x86_64.iso`. Sus artefactos de `boot_smoke.py` registran QEMU **10.2.1+ds-1ubuntu3.4**, firmware OVMF **2025.11-3ubuntu7.4** para UEFI, Ubuntu runner con KVM, máquina Q35, CPU del host, 4 vCPU, GPU virtual virtio-vga-gl/virgl y pruebas con 4096 MiB y 2048 MiB. Se usa SeaBIOS para los casos BIOS.

| Edición/arquitectura | RAM y firmware que sí arrancaron en QEMU | Disco durante el smoke boot | Gráficos durante la prueba | Alcance del resultado |
|---|---|---|---|---|
| Niri x86_64 | 2048 MiB UEFI; 4096 MiB UEFI y BIOS | Sin disco de sistema conectado | virtio-vga-gl con virgl | El sistema Live llegó al escritorio y pasó las comprobaciones del run indicado; la misma nightly también probó instalación/primer arranque Niri en QCOW2 separado. |
| XFCE x86_64 | 2048 MiB UEFI; 4096 MiB UEFI y BIOS | Sin disco de sistema conectado | virtio-vga-gl con virgl | El sistema Live llegó al escritorio y pasó el smoke test. No es una prueba de instalación desde disco ni de hardware físico. |
| Server x86_64 | 2048 MiB UEFI; 4096 MiB UEFI y BIOS | Sin disco de sistema conectado | virtio-vga-gl con virgl en la ISO Live; la sesión instalada es headless | La ISO Live, que usa XFCE mínimo para Calamares, pasó el smoke test. No equivale a probar instalación server, acceso SSH remoto ni periféricos físicos. |
| Niri aarch64 | Sin valor de arranque publicado | No probado en smoke boot | No probado en smoke boot | La CI construye y audita el contenido; esa ejecución no prueba arranque ni instalación. |
| Raspberry Pi Lite aarch64 | Sin valor medido | No probado | No probado en placa | Experimental; sin prueba de arranque de hardware en esta referencia. |
| i686 | Sin valor medido | No probado | No hay escritorio gráfico soportado | Experimental; no incluye Calamares ni sesión gráfica. |

En x86_64, **2 GiB es el mínimo de memoria verificado para llegar al escritorio Live en ese perfil virtual**, no una garantía de que todas las aplicaciones funcionen con esa memoria ni un requisito validado para equipos físicos. El caso BIOS de esta referencia se ejecutó con 4096 MiB, no con 2 GiB.

Los informes detallados, capturas, comandos QEMU, consola serie y diario de las ediciones XFCE, Server y Niri están adjuntos al run enlazado. La matriz es una instantánea del software del commit y de los repositorios rolling usados en esa build; vuelve a comprobar el run nocturno más reciente antes de tomar decisiones sobre una ISO nueva.

## Lo que aún no se puede recomendar

- **Almacenamiento:** el smoke boot Live no conecta un disco de sistema, así que no mide el espacio necesario para instalar ni para datos personales. No se publica un mínimo de almacenamiento universal. Comprueba el tamaño de la instalación y reserva espacio para tus archivos antes de particionar; respalda los datos.
- **GPU y pantalla física:** QEMU usó virtio-vga-gl/virgl. Eso valida el camino gráfico virtual, no una Intel, AMD o NVIDIA concreta, salidas externas, brillo, suspensión ni aceleración nativa.
- **aarch64, Pi e i686:** una lista de paquetes o un build exitoso no es prueba de arranque. No se asignan mínimos de memoria, firmware o almacenamiento hasta ejecutar los ensayos correspondientes.
- **Recomendación de uso diario:** 2 GiB es un resultado medido para el Live virtual, no una recomendación de comodidad. Todavía faltan perfiles repetibles de tareas reales y equipos físicos representativos para publicar recomendaciones por edición.

Para ayudar a ampliar esta matriz, envía un [informe de prueba de hardware o ISO](https://github.com/ChurrOS-GNU-Linux/ChurrOS/issues/new?template=hardware.yml) con edición, arquitectura, versión/ISO, modelo de equipo, RAM, firmware, GPU y lo que efectivamente probaste. No incluyas números de serie.
