# Notificaciones nativas

swayshell recibe avisos de aplicaciones y de `notify-send` mediante
`Quickshell.Services.Notifications.NotificationServer`, sin dependencias nuevas.
El servicio se carga de forma opcional: si falta ese plugin QML, el shell sigue
funcionando, pero no recibe notificaciones. Solo un servidor puede poseer
`org.freedesktop.Notifications` en el bus de sesión; desactiva cualquier otro
daemon de notificaciones antes de iniciar swayshell.

Los avisos aparecen arriba a la derecha con los colores y controles del tema.
Con Eleven salen abajo a la derecha, sin tapar la barra (con la barra inferior
quedan sobre el reloj), y proyectan la misma sombra que los paneles flotantes.
Muestran resumen, cuerpo como texto plano, icono local o del tema y acciones.
Un clic en la tarjeta o en «Cerrar» descarta el aviso; los botones ejecutan
la acción indicada por la aplicación y, salvo en los avisos residentes, cierran
el aviso. Un aviso residente (un reproductor con sus controles, por ejemplo)
sigue visible tras la acción hasta que lo cierras tú o la aplicación. Los
iconos con ruta local se codifican por partes, de modo que `#` o `?` en la ruta
no se leen como fragmento o consulta.

Se muestran como máximo cinco avisos visibles, incluidos los críticos; al llegar otro se descarta el no crítico más antiguo, y los críticos nunca se descartan por el límite (si hay más de cinco críticos se muestran todos y las no críticas se descartan).
Se respeta `expireTimeout` (segundos en la API de Quickshell), con cinco segundos
por defecto. El valor cero y la urgencia crítica impiden la caducidad automática.
No hay telemetría. El historial y el modo «No molestar» solo existen con los
temas Eleven y CrystalShell.

## No molestar e historial (Eleven y CrystalShell)

El panel del reloj muestra el historial (encima del calendario con Eleven,
debajo y en su propia tarjeta con CrystalShell), **agrupado por aplicación**:
primero la del aviso más reciente y, dentro de cada grupo, del más reciente al
más antiguo. Cada cabecera muestra el icono, el nombre y el número de avisos; un
clic en ella (o **Intro** y **Espacio**) pliega o despliega el grupo, y su botón
lo borra entero. Cada aviso tiene además su botón para quitarlo, y otro arriba
los borra todos. Los grupos aparecen desplegados y el plegado se recuerda solo
mientras el panel está abierto. **No molestar** se activa con su interruptor en ese
panel; Ajustes rápidos no repite el control. **Tab** recorre cabeceras y avisos de arriba
abajo y la lista se desplaza hasta el enfocado.

- Con «No molestar» no se muestran los avisos no críticos, pero quedan en el
  historial. Los críticos se muestran siempre. También se silencian los avisos
  de fallo del propio shell.
- Un aviso silenciado que no caduca solo (`expireTimeout` cero) aparece al
  desactivar «No molestar», si sigue vivo. Al cambiar a un tema sin historial
  los avisos vuelven a mostrarse.
- El historial guarda hasta 50 entradas, con la aplicación (80 caracteres), el
  resumen (160) y el cuerpo (500) como texto plano. No conserva las acciones.
- Los avisos marcados como transitorios no se guardan. Un aviso que sustituye a
  otro ocupa una sola entrada.
- El historial vive solo en memoria: no se escribe en disco y se pierde al
  reiniciar el shell.

Para comprobarlo en una sesión Wayland con swayshell activo:

```sh
notify-send 'Prueba' 'Notificación nativa'
notify-send -u critical 'Importante' 'Este aviso permanece hasta cerrarlo'
notify-send -t 1500 'Breve' 'Caduca en un segundo y medio'
```
