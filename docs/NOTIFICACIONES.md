# Notificaciones nativas

swayshell recibe avisos de aplicaciones y de `notify-send` mediante
`Quickshell.Services.Notifications.NotificationServer`, sin dependencias nuevas.
El servicio se carga de forma opcional: si falta ese plugin QML, el shell sigue
funcionando, pero no recibe notificaciones. Solo un servidor puede poseer
`org.freedesktop.Notifications` en el bus de sesión; desactiva cualquier otro
daemon de notificaciones antes de iniciar swayshell.

Los avisos aparecen arriba a la derecha con los colores y controles del tema.
Muestran resumen, cuerpo como texto plano, icono local o del tema y acciones.
Un clic en la tarjeta o en «Cerrar» descarta el aviso; los botones ejecutan
la acción indicada por la aplicación y cierran el aviso.

Se muestran como máximo cinco avisos visibles, incluidos los críticos; al llegar otro se descarta el no crítico más antiguo, y los críticos nunca se descartan por el límite (si hay más de cinco críticos se muestran todos y las no críticas se descartan).
Se respeta `expireTimeout` (segundos en la API de Quickshell), con cinco segundos
por defecto. El valor cero y la urgencia crítica impiden la caducidad automática.
No hay historial, telemetría ni un modo «no molestar» nuevo.

Para comprobarlo en una sesión Wayland con swayshell activo:

```sh
notify-send 'Prueba' 'Notificación nativa'
notify-send -u critical 'Importante' 'Este aviso permanece hasta cerrarlo'
notify-send -t 1500 'Breve' 'Caduca en un segundo y medio'
```
