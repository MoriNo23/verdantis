# toast-badge-pendientes Specification

## Purpose

Hacer visible la cola de entrada: con dos toasts en pantalla, el resto de las
notificaciones esperan sin señal visual. Una franja compacta debajo de la pila
informa cuántas hay pendientes, sin alterar el orden ni la capacidad.

## Requirements

### Requirement: Badge de pendientes

Cuando haya una o más notificaciones en `_pending`, el daemon SHALL mostrar una
franja layer-shell debajo de la pila con el texto `+N notificación(es) en espera`
(singular para 1, plural para el resto). Con la cola vacía SHALL ocultarla. El
badge SHALL ubicarse debajo de la última card respetando el `STACK_GAP`, usar el
mismo acento `#80cbc4` y NO SHALL tomar foco de teclado (`keyboard_mode=NONE`,
`focusable=False`).

#### Scenario: Ráfaga con la pila llena

- **WHEN** llegan 5 notificaciones y se muestran 2
- **THEN** el badge indica "+3 notificaciones en espera" debajo de la pila

#### Scenario: La cola se vacía

- **WHEN** entran las pendientes hasta vaciar la cola
- **THEN** el badge se oculta

#### Scenario: Cierre en cola actualiza el badge

- **WHEN** se cierra por D-Bus una notificación que todavía estaba pendiente
- **THEN** el contador del badge baja en uno

### Requirement: El badge no cambia la semántica de la cola

El badge SHALL ser solo informativo: la cola sigue siendo FIFO por llegada, con
capacidad fija de 2 toasts visibles y sin reordenamiento por `urgency` (specs
`toast-orden-llegada` y `toast-stack`). El badge SHALL NO ser clickeable ni
emitir `ActionInvoked`.

#### Scenario: Mezcla de urgencias

- **WHEN** la cola mezcla `low`, `normal` y `critical`
- **THEN** el badge cuenta el total y el orden de entrada no cambia

### Requirement: Atajo al centro desde la fila de app

Cada toast visible con cola pendiente y sender identificable SHALL mostrar en
su fila de app un atajo al centro con icono de bandeja y el número de la cola
viva, sin texto ("N no leídas" se lee por el icono). El número SHALL seguir a
`_pending` en cada cambio de la cola, no quedar congelado en el valor que tenía
la card al nacer. Si la cola se vacía, el atajo SHALL desaparecer.

El click SHALL aceptarse en toda la fila de app (no solo en el pill visual) y
SHALL pausar el pump, abrir el centro y traspasar la cola pendiente a "Sin
leer"; el toast clickeado SHALL cerrarse y los demás toasts visibles también,
para no quedar como layer-shell encima de la ventana normal del centro.

#### Scenario: Ráfaga de tres

- **WHEN** llegan 3 notificaciones y se muestran 2 con 1 en cola
- **THEN** ambas cards visibles muestran el atajo con "1"

#### Scenario: Click en el atajo

- **WHEN** el usuario clickea la fila de app de un toast con 1 pendiente
- **THEN** el centro se abre en "Sin leer 1", no quedan toasts flotando encima
  y las cards cerradas quedan en el historial

#### Scenario: La cola se vacía

- **WHEN** la última pendiente pasa a visible o se descarta
- **THEN** el atajo desaparece de las cards que siguen en pantalla
