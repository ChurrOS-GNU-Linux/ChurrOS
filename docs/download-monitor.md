# Monitor de las ISO públicas

El workflow [Public ISO download monitor](../.github/workflows/download-monitor.yml) se ejecuta el primer día de cada mes y también se puede lanzar manualmente desde GitHub Actions. Solo tiene permisos `contents: read`: no publica, sustituye ni elimina archivos y no sube copias de las ISO como artefactos.

## Qué verifica

1. Lee el índice de `https://download.churroslinux.org/`, elige el manifiesto versionado de mayor versión y exige su `.minisig` correspondiente; si falta esa firma, el monitor falla en vez de usar una anterior.
2. Verifica esa firma con `minisign` y la clave pública versionada en `archiso/airootfs/usr/share/churros/churros-release.pubkey` **antes de confiar en los hashes**.
3. Comprueba que el índice enlace cada archivo ISO declarado.
4. Descarga cada ISO en streaming, calcula SHA-256 sin guardarla en disco y compara el resultado con el manifiesto firmado. El flujo actual consume aproximadamente el tamaño total de las ISO publicadas; se programa mensualmente para no generar una descarga de varios gigabytes cada día.
5. Si una suma no coincide, hace una lectura independiente más. Si ambas discrepan del manifiesto, marca una incidencia de integridad; una respuesta HTTP fallida, timeout o transferencia incompleta queda marcada como disponibilidad/transferencia. Las peticiones transitorias tienen reintentos limitados.

El resultado queda en el resumen del job y en sus logs; un fallo del job es visible en la pestaña Actions. El workflow no crea issues ni envía mensajes, y nunca imprime secretos. La respuesta ante una alerta corresponde al mantenedor general que figura en [MAINTAINERS](../MAINTAINERS), actualmente `@Hoyuse`; quien mantenga las descargas debe volver a ejecutar el monitor después de una caída temporal y revisar el origen si la firma o el checksum falla de forma reproducible.

El monitor valida solo los archivos que declara el manifiesto firmado más reciente. No prueba la velocidad del servidor, todos los mirrors, la autenticidad del servidor frente a compromiso de su clave, ni una ISO diferente a la publicada.
