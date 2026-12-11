# centro-notificaciones Specification

## Purpose

Dar acceso al historial archivado y a la cola de notificaciones sin leer desde
la bandeja del sistema: un ícono StatusNotifierItem propio en el systray de KDE
y una ventana GTK4 con tres densidades de lectura, que reemplaza lo único que el
applet de Plasma no puede dar (su lista solo lee el modelo de SU daemon, inválido
mientras Verdantis es dueño de `org.freedesktop.Notifications`).

## Requirements

### Requirement: El ícono se registra en el systray del sistema

El daemon SHALL exportar `org.kde.StatusNotifierItem` en `/StatusNotifierItem`
y registrarse en `org.kde.StatusNotifierWatcher`. Las propiedades SHALL incluir
`Id`, `Category`, `Status`, `IconName`, `IconPixmap`, `Menu`, `ItemIsMenu` y un
`Title` que incluya la cantidad de no leídas cuando sea mayor que cero. Sin
watcher (o sin systray) el daemon SHALL seguir sirviendo notificaciones: la
bandeja es aditiva, nunca un requisito de arranque.

#### Scenario: Systray presente
- **WHEN** el daemon arranca en una sesión Plasma
- **THEN** el watcher lista el ítem y el ícono aparece junto al resto

#### Scenario: No leídas en el tooltip
- **WHEN** hay 3 notificaciones sin leer
- **THEN** el `Title` del ítem dice "Verdantis — 3 sin leer"

#### Scenario: Systray ausente
- **WHEN** `StatusNotifierWatcher` no existe (sesión sin bandeja)
- **THEN** el ítem queda exportado, el daemon no falla y los toasts siguen

### Requirement: Click izquierdo abre el centro

`Activate` y `SecondaryActivate` SHALL abrir (o traer al frente) la ventana del
centro. La ventana SHALL crearse en el primer uso, no al arrancar: el daemon no
tiene ventanas visibles hasta que se pide el centro. Al abrir, la cola pendiente
SHALL traspasarse a "sin leer" y el pump de toasts SHALL pausarse: lo que
esperaba turno no desfila como toast y se maneja en la ventana. Los toasts que
estén visibles en ese momento SHALL cerrarse (quedan en el historial) para que
no floten como layer-shell encima de la ventana normal. Mientras el centro está
abierto, las notificaciones nuevas esperan en la cola (con su badge `+N`) hasta
que se cierre.

#### Scenario: Activar el ícono
- **WHEN** el usuario hace click izquierdo en el ícono habiendo 8 en cola
- **THEN** la ventana "Notificaciones" se abre con esas 8 en "Sin leer" y no
  aparecen toasts nuevos mientras esté abierta

#### Scenario: Cerrar y reabrir
- **WHEN** el usuario cierra el centro y llega una notificación nueva
- **THEN** el toast vuelve a mostrarse y la próxima apertura la suma a "Sin leer"

### Requirement: El menú del ícono ofrece abrir y limpiar

El ítem SHALL exponer un `com.canonical.dbusmenu` en `/MenuBar` con, como
mínimo, "Abrir historial" y "Limpiar historial". Los ids SHALL ser estables
entre llamadas (el host cachea el layout) y `Event("clicked")` SHALL ejecutar la
acción del ítem. Cuando hay no leídas, el label de "Abrir historial" SHALL
incluir la cantidad.

#### Scenario: Limpiar desde la bandeja
- **WHEN** se activa "Limpiar historial"
- **THEN** `history_store.clear()` borra registros e iconos, y el centro
  abierto se refresca

#### Scenario: Contador en el menú
- **WHEN** hay 2 no leídas y se abre el menú del ícono
- **THEN** el ítem dice "Abrir historial (2 sin leer)"

### Requirement: El centro lista no leídas e historial

La ventana SHALL leer `history_store.read()` y mostrar las últimas 100
notificaciones, la más reciente primero, precedidas por las no leídas en orden
de llegada. Cada tarjeta SHALL mostrar avatar (imagen archivada, icono de la app
o fallback), app y antigüedad relativa, título (o la app si no hay summary),
body sin URLs y acotado a 200 caracteres, y una marca visual de no leída. Sin
registros SHALL mostrar un estado vacío explicativo.

#### Scenario: Tarjeta desde un registro
- **WHEN** el registro dice app "Brave", summary "Código de verificación"
- **THEN** la tarjeta muestra esas dos líneas y "hace 5 min" si tiene 5 minutos

#### Scenario: Historial vacío
- **WHEN** no hay registros ni no leídas
- **THEN** la ventana muestra el estado vacío en vez de una lista en blanco

### Requirement: Tres densidades con selector visible

La ventana SHALL ofrecer tres modos —"Compacto", "Cómodo" y "Detalle"— con un
selector de ícono + texto siempre visible. "Cómodo" SHALL ser el modo inicial.
"Compacto" prioriza cantidad (una línea de contexto por aviso); "Cómodo" muestra
avatar, título, resumen de dos líneas y acciones al pasar el mouse; "Detalle"
divide lista y vista previa, con el cuerpo completo y las acciones explícitas.
El modo elegido SHALL conservarse durante la sesión.

#### Scenario: Cambiar de densidad
- **WHEN** el usuario toca el ícono "Detalle"
- **THEN** la ventana muestra la lista a la izquierda y la notificación abierta
  a la derecha sin perder el filtro activo

#### Scenario: Vista previa en Detalle
- **WHEN** el usuario activa una fila de la lista maestra
- **THEN** el panel derecho muestra esa notificación (no abre el enlace)

### Requirement: Filtros Sin leer / Todas

La ventana SHALL ofrecer dos filtros con contador: "Sin leer" (solo la cola
traspasada) y "Todas" (no leídas primero, después el historial). La primera
apertura SHALL arrancar en "Sin leer" si hay no leídas; en caso contrario, en
"Todas".

#### Scenario: Filtro Sin leer
- **WHEN** hay 3 no leídas y 20 archivadas
- **THEN** "Sin leer 3" muestra solo esas 3 y "Todas 23" muestra las 23

### Requirement: Acciones explícitas por notificación

Cada no leída SHALL poder abrirse, copiarse (si tiene código de verificación) o
descartarse. "Abrir" SHALL disparar `ActionInvoked`/la URL archivada, nunca un
click implícito al seleccionar la fila. "Descartar" SHALL quitarla de "Sin leer"
y emitir `NotificationClosed` con razón 2 (usuario); el registro permanece en el
historial. El encabezado SHALL permitir marcar todas como leídas y limpiar el
historial; la limpieza desde el encabezado SHALL pedir confirmación antes de
borrar (desde el menú de la bandeja se ejecuta directo, porque ya es una acción
deliberada). En filas archivadas (ya vistas), "Abrir" SHALL limitarse a la URL.

#### Scenario: Abrir una no leída con acciones
- **WHEN** el usuario toca "Abrir" en una no leída que trae `actions`
- **THEN** se emite `ActionInvoked` con la key elegida y luego el cierre con
  razón 2, y la fila desaparece de "Sin leer"

#### Scenario: Descartar
- **WHEN** el usuario toca "Descartar" en una no leída
- **THEN** la fila desaparece de "Sin leer" y la notificación sigue en "Todas"

#### Scenario: Click en una fila archivada
- **WHEN** el usuario activa una fila ya vista con URL
- **THEN** no se reproduce el toast; "Abrir" abre la URL archivada

#### Scenario: Limpiar desde el encabezado
- **WHEN** el usuario toca el tacho del encabezado
- **THEN** el historial se conserva hasta que confirme "Limpiar" en el diálogo

### Requirement: Foco y encabezado van por la identidad de marca

El centro SHALL conservar el anillo de foco de los botones (accesibilidad) pero
teñirlo con el acento `#80cbc4`, no con el azul de Adwaita por defecto. El
encabezado SHALL usar la misma escala visual del toast: título en negrita y
más grande que el resto de la ventana. El fondo de la ventana SHALL ser opaco
y distinto del de las filas para que las cards se lean apoyadas, y las acciones
SHALL verse también al navegar con teclado, no solo con hover.

#### Scenario: Foco del botón Limpiar
- **WHEN** el botón "Limpiar" recibe el foco por teclado
- **THEN** su anillo es de 2 px en `#80cbc4` y el foco sigue siendo visible

#### Scenario: Jerarquía del encabezado
- **WHEN** se abre el centro
- **THEN** "Notificaciones" se lee en negrita y mayor tamaño que las etiquetas
  de las tarjetas

### Requirement: La ventana no retiene al daemon

Cerrar la ventana SHALL ocultarla, no destruirla ni terminar el daemon, y
Escape SHALL hacer lo mismo. Al ocultarse SHALL reanudarse el pump de toasts. El
daemon SHALL seguir atendiendo Notify con la ventana oculta.

#### Scenario: Cerrar el centro
- **WHEN** el usuario cierra la ventana o pulsa Escape
- **THEN** la ventana se oculta, el pump se reanuda y el daemon sigue vivo en
  D-Bus
