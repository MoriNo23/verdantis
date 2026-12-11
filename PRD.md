# PRD — Verdantis

Producto: daemon de notificaciones de escritorio para Wayland (KDE Plasma 6).
Versión del documento: 1.1 (ciclo 0.13.0). Fuente de verdad del *comportamiento*:
`openspec/specs/` — este PRD es el mapa de producto; si algo difiere, manda el spec.

## 1. Resumen

Verdantis es el dueño de `org.freedesktop.Notifications` en el bus de sesión y dibuja
los toasts con GTK4 + GSK + gtk4-layer-shell (sin cairo en el pipeline de dibujo), sin
depender de Plasma. Reemplaza a mako/deadd. Corre como servicio de usuario
(`systemd --user`) desde el mismo repo.

## 2. Problema

- Los daemons genéricos no respetan el stack en Wayland/KWin ni el look propio.
- Con ráfagas (reconexión de red, VPN, pestañas del navegador) los toasts aparecen
  todos juntos, se tapan entre sí y expiran en bloque.
- El texto sobre fondos translúcidos se destiñe cuando el fontconfig del usuario usa
  antialiasing subpixel (issue conocido de pangocairo).

## 3. Usuario

Usuario único: MoriNo23 (autor). Sin telemetría ni multiusuario. El **verificador
visual** del producto es el agente (spec `verificacion-visual`): manda notificaciones
de prueba, toma capturas e inspecciona la pantalla por su cuenta; el usuario puede
aportar su percepción pero no es la fuente exclusiva.

## 4. Objetivos

1. Cumplir el contrato freedesktop 1.2 (Notify, CloseNotification, ActionInvoked,
   NotificationClosed, capabilities honestas).
2. Pila predecible: nada se tapa, nada salta la fila, el orden es el de llegada.
3. Render legible y estable en cualquier equipo (texto nítido, sin franjas de color).
4. Diagnosticable: historial en disco + replay y lista por CLI (`verdantis replay`
   / `verdantis list`).

## 5. Requisitos funcionales

### R1 — Pila acotada y fila FIFO

- Máximo **2 toasts simultáneos** (`MAX_VISIBLE`); los demás esperan en `_pending`.
- **Un toast no se crea hasta que hay hueco visual**: las que esperan son datos,
  sin popup, sin ventana y sin timer.
- El hueco se libera cuando el toast **vence por timer** o el usuario lo **cierra**
  (click en la franja/X, `CloseNotification`, `replaces_id`, dedup); entonces entra
  **la primera de la fila**.
- La `urgency` NO influye en la posición ni en la capacidad: solo duración y estilo.
- El timeout de cada toast arranca **cuando se muestra**, no cuando llega.

### R2 — La pila nunca solapa

- Gap de 12 px entre cards; offsets acumulados con las alturas REALES de cada card.
- Reflow al expandir/contraer ("Ver más"), al re-wrappear por hover y al entrar/salir
  cualquier toast.
- El toast que entra reserva su hueco **antes** de mapear su superficie: su primer
  frame ya está debajo del de arriba; nunca se lo ve tapando a otro.

### R3 — Texto nítido en cualquier equipo

- Todo el texto del card (app, título, body con markup, labels de acciones) se
  rasteriza con GSK (`append_layout`), que resuelve el antialiasing en el
  renderer; ya no se fija `_FONT_OPTIONS` ni se usa `_create_layout(cr)`.
  El cambio no altera métricas (alto del card, wrap, cap de líneas) ni paleta.

### R4 — Interacción

- Click emite `ActionInvoked` con la key real del sender y/o abre la URL con
  `xdg-open`. **Nunca** lanza la app (abría ventanas duplicadas del navegador).
- Franja de descarte + X solo cierran ese toast; el resto queda como está.
- `expire_timeout`: `0` = persistente (no vence), `>0` = ese valor, `<0` = default
  del server (6000 ms).

### R5 — Contenido del toast

- Slot de imagen izquierda de 80 px en TODOS los toasts: imagen de la notificación
  → icono de la app (`.desktop` exacto) → placeholder con la inicial. Nunca `None`.
- Body sanitizado (`_strip_urls`): el URL del sitio que inyectan los navegadores no
  colapsa el texto; el click sigue usando la URL extraída.
- Navegadores: la línea de app muestra "Brave - <título>" sin duplicar el título.

### R6 — Persistencia y replay

- Cada `Notify` **no `transient`** se archiva en
  `$XDG_DATA_HOME/verdantis/history.jsonl` (+ copia de los bytes del icono) para que
  `verdantis replay` vuelva a mostrar "cómo se veía X app tal cual" **en producción**.
  Tope de 1000 registros (rotación, borrando también sus iconos) y 256 KB por icono.
- El replay **no pasa por el bus**: reconstruye el toast con el render real
  (`ToastWindow` o el fallback X11, misma elección de rama que el one-shot). Por eso
  no re-archiva, no lo filtra la dedup y funciona aunque el daemon no sea el dueño de
  `org.freedesktop.Notifications`. A cambio no hay sender: click = `xdg-open` de la
  URL archivada, sin `ActionInvoked`.
- `verdantis list [--last N] [--app X]` lista el historial; `verdantis replay
  [--last N] [--app X] [--id N] [--duration MS]` los muestra uno por uno;
  `verdantis clear --yes` borra historial e iconos (irreversible, sin `--yes` no toca
  nada). `--id` toma el match más reciente: los ids se repiten entre reinicios del
  daemon y el JSONL acumula hasta 1000 registros.

### R7 — Verificación visual por el agente

- La confirmación de cómo se ven los toasts la da el agente: puede sacar capturas
  e inspeccionar la pantalla (spec `verificacion-visual`).

## 6. Fuera de alcance

- **Dashboard web** (Flask/`127.0.0.1:8777`): retirado en v0.12.0; el replay es por CLI
  y no vuelve (YAGNI: nadie lo consumía).
- Capacidad configurable por CLI/esquina (nadie la pidió; YAGNI).
- Reordenar la fila por urgencia o "importancia": viola la regla de llegada.
- Sonidos (`sound-name`/`suppress-sound` se ignoran; no se anuncia "sound").
- `_bg_alpha` por urgency: código muerto (se asigna, `_draw` no lo lee) — deuda
  documentada, fuera de este ciclo.
- PyGObject 3.58 (solo sdist; el venv vive de la .so de girepository del sistema).
- X11 como target primario: el fallback es GTK4 (`x11_window`, sin layer-shell,
  anclaje reposicionado con Xlib/EWMH); no hay Qt en el proyecto.
- Replay por bus (re-emitir `Notify`): se vería el stack real pero re-archivaría el
  historial y la dedup se tragaría los repetidos.

## 7. Verificación

| Requisito | Cómo se comprueba |
|---|---|
| R1, R4 | `tests/test_contrato_dbus.py` (razones de cierre, replaces/dedup sin emisión, caps, `spec_version`) + `tests/test_auditoria_fixes.py` (tope de cola, hueco liberado, margins) |
| R3 | spec `toast-texto-nitido` + verificación visual del agente |
| R6 | `tests/test_replay_cli.py` (store, selección, mapeo registro→toast, archivo/transient del daemon) + `tests/test_tests_replay_cli.py` (metatests que inyectan el bug y exigen que el test lo detecte) |
| R7 | verificación visual del agente (spec `verificacion-visual`) |
| Regresión global | suite completa verde (231 tests, ~3 s; 229 en CI porque 2 self-checks visuales se saltean sin display), en local y en CI (`.github/workflows/ci.yml`); el `pre-push` la exige antes de cada push |

## 8. Dependencias y plataforma

- Python 3.13 en `.venv/` (venv clásico; la migración a uv está bloqueada).
- apt: GTK 4.18.6 (`libgtk-4-1` / dev), `gtk4-layer-shell` 1.0.4
  (`libgtk4-layer-shell-dev`), `python3-gi` (girepository).
- pip (`requirements.txt`): PyGObject, pycairo (solo para el font map de Pango), pytest.
  Sin Qt ni Flask; cairo NO participa en el pipeline de dibujo (render GSK puro).
- systemd: `verdantis.service` (Type=dbus, dueño del nombre del bus).

## 9. Estado y pendientes del ciclo

- Hecho (0.15.1): migración GTK4 + GSK con vibrancia oscura (gradiente, hairline,
  sombra, botones con pressed que hunde), botón Copiar código de verificación,
  contraste AA corregido sobre wallpaper claro, dependencias auditadas (pip 26.3).
  Historial/replay por CLI, rama de backend unificada y metatests de sensibilidad.
- Hecho: verificación visual del replay por el agente (captura real de un registro
  con actions, imagen circular y app-label compuesto, v0.15.4).
- Hecho (0.15.6): tests de funcionamiento y visuales en vivo
  (`scripts/dbus_check.py`, `scripts/visual_check.sh` + golden). Dos bugs
  encontrados y corregidos: `CloseNotification` de una notificación todavía en
  cola no emitía `NotificationClosed` (la app quedaba esperando), y el alto del
  card no reservaba la fila del botón Copiar (se dibujaba fuera del card y era
  invisible en el desktop).
- Hecho (0.15.7): botones neutros (blanco 7 % / 11 % / 4 %): el acento como fill
  salía gris verdoso (`#41575F`) sobre la card. Etiquetas semibold y sombra
  interior de 2 px al presionar (cierra el hueco con `toast-vibrancia`).
  Specs y tokens del mockup actualizados.
- Hecho (0.15.8): la banda "Copiar código" existe solo cuando hay código
  (26 de 1000 notificaciones del historial lo traen). Antes se reservaba siempre
  y, al hacerse visible, metía una banda de 36 px en casi todos los toasts.
- Hecho (0.15.9): `_parse_actions` partía la lista PLANA de D-Bus (`[key,label,...]`)
  en los dos primeros caracteres de cada string: los botones del desktop mostraban
  "a" y "e" en vez de "Marcar como leída"/"Responder". Acepta lista plana y pares.
- Hecho (0.15.10): el hover ya no reacomoda la card. El rail de descarte (28 px)
  queda reservado siempre: columna de texto 212 px constante, el hover solo tiñe
  el rail (la X pasa de 30 % a 95 %). Antes el hover reservaba 80 px, el texto
  re-wrapeaba y la pila se reacomodaba con el mouse encima. Body sin justificar
  (ríos a 212 px). Copiar confirma con "Copiado" 1.4 s sin mover el layout.
- Hecho (0.16.0): centro de notificaciones propio. Ícono `StatusNotifierItem`
  en el systray de KDE (click izquierdo abre el centro; derecho: abrir/limpiar)
  y ventana GTK4 con las últimas 50 del historial como tarjetas (misma card:
  radio 14 y fondo del toast), de solo lectura. No reutiliza el applet de
  Plasma: solo lee el modelo de SU daemon (inválido mientras seamos dueños del
  nombre) y es GPL frente a MIT.
- Hecho (0.16.1): el centro NO reproduce toasts al click. Reproducir queda solo
  en el CLI (`verdantis replay`), que es quien elige duración y filtros; el
  centro muestra y limpia.
- Hecho (chore, sin bump): verificación visual determinista. `scripts/gsk_shot.py` dibuja
  el toast offscreen (mismo `do_snapshot` GSK) a PNG y `visual_check.sh` compara
  contra `tests/golden/toast-offscreen.png`: no depende de KWin, del wallpaper,
  del panel ni de que la sesión esté destrabada (con la pantalla bloqueada KWin
  responde `ScreenShot2.Error.NoAuthorized`). La captura del desktop queda como
  smoke opcional (`--live`) y ya no se compara píxel a píxel: el panel mueve la
  card y la golden vieja (`toast-vibrancia.png`) era no determinista.
- Hecho (0.17.0): escala tipográfica y pulido del centro. Toast con jerarquía
  real título 13 / body 12 / app 11 (antes 11/11/10: solo el peso marcaba el
  nivel); `calc_card_height` deriva del mismo `_BODY_FS` y el cap de 3 líneas
  sigue acotando el card a ≤220 px. Centro con fondo opaco propio, encabezado
  en negrita y anillo de foco del botón "Limpiar" en `#80cbc4` (antes azul
  Adwaita), conservando accesibilidad. La golden offscreen se regeneró con la
  nueva escala.
- Hecho (0.18.0): comportamiento que faltaba del applet de KDE. Un `critical`
  (`urgency=2`) **no expira** aunque traiga `expire_timeout` (antes duraba 1.5x y
  desaparecía) y lleva un rail de acento `#ef9a9a` en el borde izquierdo, que la
  app no puede sobrescribir con `hints["accent"]`. Badge layer-shell debajo de la
  pila con "+N notificaciones en espera": hace visible una cola que antes era
  invisible, sin tocar el FIFO ni la capacidad de 2. El click del body quedó como
  estaba (freedesktop 1.2: `default` si el sender lo proveyó, si no `xdg-open`):
  no se cae a la primera acción para no disparar una acción destructiva invisible.
- Hecho (chore, sin bump): cierre de los dos frentes opcionales.
  (a, retirado) **Dependencias de `mockups/`** (el directorio se eliminó en
  v0.20.1, `d063de8`): `pnpm audit` pasó de 35 advisories
  (2 critical, 8 high, 17 moderate, 3 low) a **0**. `next`/`eslint-config-next`
  16.3.8 → 16.4.6 (RCE/DoS y todas sus transitives: undici, zod, body-parser,
  hono, qs, systeminformation, ip-address, fast-uri); el `minimatch` 10.2.6 que
  quedaba vía `shadcn > ts-morph > @ts-morph/common` se forzó a `^11.0.1` con
  `overrides` en `pnpm-workspace.yaml` (pnpm 11 ya no lee `pnpm.overrides` de
  `package.json`). `pnpm build` genera las 6 rutas estáticas OK. `pnpm lint`
  también quedó limpio (0 errores, 0 warnings): se corrigieron los 14 errores
  preexistentes (interfaces vacías → type aliases, `any` → `never`/`unknown`,
  `{}` → `object`, `<a>` interno → `<Link>`, comillas escapadas, import muerto)
  y el texto de versión del nav (0.9.0 → 0.18.0).
  (b) **Verificación visual real**: con la sesión desbloqueada (`loginctl
  unlock-session`, captura con `spectacle`, re-bloqueo inmediato) se confirmó en
  pantalla el rail rojo del critical, la escala 13/12/11 y el badge "+N
  notificaciones en espera" **debajo** de los dos toasts. La sesión quedó
  bloqueada como estaba. CI real de GitHub también verde: `144 passed, 2
  skipped`, `pip-audit` y `pip check` limpios.
- Hecho (0.18.1): sombra real y desmonte del monopólito. La surface layer-shell
  ahora mide la card + 12 px (arriba/lados) y +28 px (abajo: dy 8 + blur 18), con
  márgenes compensatorios para que la card siga a 16 px del borde y el offset de
  pila siga sumando. Verificado en vivo: la sombra se ve sobre el contenido debajo
  de la card (píxeles ~20 vs ~31 de fondo), sin moverla. `toast_window.py` pasó
  de 1598 a 990 líneas: salieron `toast_helpers.py` y `toast_core.py`, con
  re-exports para no romper ningún import existente. Suite 151 tests.
- Hecho (0.18.3): el fondo de la surface agrandada era el background opaco
  del tema GTK y se veía como un bloque negro rectangular detrás del toast,
  tapando la sombra. `_add_window_css()` registra `background: transparent`
  para la ventana del toast y del badge. Verificado en vivo: se lee el
  contenido detrás del card y no hay bloque; la sombra queda sobre el fondo real.
- Hecho (0.18.4): el X rosa flotante se reemplaza por un botón circular
  neutro de 24 px con los tokens de los botones de acción (7 % / 11 % / 4 %),
  X gris de 10 px, brillo interior y hundimiento al presionar. Se eliminó el
  flood rojo del rail (32/45 %) y el salto 30 %→95 % de la X. Hit-rect sigue
  siendo el rail completo de 28 px, cero reflow. Spec `toast-franja-descarte`
  reescrita + 4 tests TDD; golden offscreen regenerada.
- Hecho (0.18.5): siete hallazgos cerrados. Los iconos del
  historial llevan token único (antes dos reinicios con el mismo id
  sobrescribían el PNG de un registro viejo); los hints binarios ya no se
  guardan como texto en JSONL (16 KB de image-data generaban ~57 KB); URL
  locales en decimal/hex se detectan antes de `xdg-open`; un `prepare()`
  fallido emite `NotificationClosed`; el replay de un critical es persistente;
  CI gateaba `pnpm audit` + build de mockups (retirado con `mockups/`); y las imágenes se recortan antes
  de `cover` para centrar el sujeto, también en el banner. Fallback X11
  ejecutado en vivo: se mapea y posiciona correctamente (360x108 en +990+16).
- Hecho (0.18.6): re-auditoría del fix anterior. `_recortar_transparente`
  recorria cada pixel en Python: una imagen de 2000x2000 tardaba ~0.8 s y
  congelaba el daemon. Tope de 512x512: por encima se usa la imagen tal cual
  (las fotos grandes no traen padding que centrar). Test + golden intacta.
- Hecho (0.18.7): fallback X11 probado de punta a punta bajo XWayland real
  (4 esquinas, cierre por X y por Escape, vencimiento por timer). Encontrado y
  corregido el desajuste de diseño: la ventana X11 medía exactamente la card
  y recortaba la sombra. Ahora usa `surface_size` + márgenes compensatorios
  (`x11_geometry`) y CSS transparente, igual que la surface layer-shell.
- Hecho (0.18.8): ninguna card queda sin texto. Las notificaciones de
  navegador sin body visible (vacío, espacios o URL sanitizada) dejaban el
  título plegado en la línea de app y mostraban un hueco grande. `browser_labels`
  (compartida por daemon y replay) despliega el título en su fila cuando no hay
  body; si faltan título y body, la card muestra "Notificación". Spec
  `toast-body-colapso` + 5 tests TDD.
- Hecho (0.18.9): notificaciones largas de Thunderbird. El chevron de
  'Ver más' usaba una variable `acc` borrada en el cambio de botones neutros
  (NameError sólo con body >3 líneas). Además `_body_layout` dibujaba sin
  ellipsize: medíamos 3 líneas pero pintábamos 6 y el texto se metía detrás
  de los botones. Ahora dibuja con ellipsize y el body baja a 11 px para que
  la jerarquía contra el título de 13 px sea clara. Golden regenerada.
- Hecho (0.18.10): iconos de app alineados con Plasma. La causa de que
  Thunderbird no mostrara logo era doble: `_icon_from_theme` llamaba
  `lookup_icon` con la firma de GTK3 (TypeError escondido por un `except`) y
  el daemon ignoraba `hints["desktop-entry"]`, que es la fuente canónica que
  KDE resuelve con `KService::serviceByDesktopName`. Ahora `desktop-entry`
  manda sobre `app_name` (localizado) en daemon y replay, y el lookup usa la
  firma GTK4 con `get_file()` + `new_from_file_at_scale`. Spec + 7 tests TDD.
- Hecho (0.18.11): el nombre de app toma el color promedio del icono
  (`_icon_tint`), con piso de luminancia 0,25 para no romper AA. Sin icono
  cae al color base. Golden regenerada (el reftest ahora incluye el icono que
  antes no resolvía). Spec `toast-iconos-app` + 3 tests TDD.
- Hecho (0.18.12): CI encontró dos fallos que el entorno local escondía.
  Los tests de icono dependían de Thunderbird instalado (no está en el runner
  Ubuntu) y `toast_helpers` llamaba `_resample` sin importarlo desde que se
  dividió el módulo — un NameError silencioso tras un `except`. Tests
  autocontenidos con un `.desktop` temporal + import explícito. 190 tests.
- Hecho (0.19.0): identidad visual propia. El estudio HTML del usuario se
  exportó a PNG transparente (marca 512 px, squircle, escalas 16–128 y
  wordmark 1600x520) y reemplaza la "V" dibujada a mano en la bandeja; el
  icono entra al tema hicolor desde `install.sh`. README presentable con
  banner, badges de CI/versión/Python/GTK/licencia, NOTE de plataforma,
  sección de brand assets y enlaces a specs. PRODUCT describe el isotipo.
  Corregido el primer export (dibujado al doble con setTransform y recortado).
- Push a `origin/main`: al día (últimos commits de este ciclo subidos).
- Hecho (0.18.2): `image-data` sin path de archivo ya se archiva como PNG en el
  directorio de iconos (`history_store.write_icon`), con el mismo `avatar_file`
  que un favicon copiado de `/tmp`. Antes el replay caía al icono de la app.
- Riesgo abierto: el usuario vio una vez un "toast de más" en la transición de
  cierre→entrada. Por código no puede existir un tercero (la creación está guardada
  en los dos únicos call sites de `_show_popup`); hipótesis restante: la superficie
  cerrada tarda un frame en desmapearse en el compositor. Fix contingente (crear el
  entrante un frame después del cierre) solo si vuelve a verse.
