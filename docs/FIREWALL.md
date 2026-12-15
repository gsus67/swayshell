# Conexiones y registros del cortafuegos

Las pestañas Conexiones y Registros consultan datos reales como usuario normal.
No cambian el cortafuegos, no solicitan autenticación y no ejecutan operaciones
con privilegios. Se actualizan al abrir la pestaña y con el botón Actualizar;
la instantánea anterior se sustituye, incluso si la consulta falla.

Conexiones ejecuta `ss -H -tunap`. Muestra hasta 100 sockets TCP/UDP en
escucha o establecidos (incluidos los UDP `UNCONN`, sockets ligados a un puerto),
con protocolo, estado, dirección local, dirección remota y proceso cuando sea
visible para el usuario. Omite líneas malformadas, protocolos ajenos y estados
transitorios. Un socket visible no implica que una regla permita su tráfico.

Registros ejecuta `journalctl -u firewalld -n 100 --no-pager -o short`.
Son las últimas 100 líneas del diario de esa unidad, no un historial universal
de paquetes ni los registros de otros motores. El diario puede estar vacío o
ser inaccesible; la interfaz distingue falta de permisos, herramienta ausente
y fallo de consulta. Si journalctl advierte de visibilidad parcial, se muestra
el aviso incluso cuando devuelve algunas entradas con éxito.

Ambos ejecutables se resuelven mediante `shutil.which`; se exige una ruta
absoluta y se usan únicamente argumentos fijos, sin intérprete de comandos.
Cada consulta tiene un plazo de 8 segundos. El análisis está limitado a 1 048 576
caracteres de salida y 100 filas, con campos de hasta 512 caracteres y líneas del diario
de hasta 1024 caracteres. Se eliminan marcado, escapes de terminal y caracteres
de control; QML muestra los datos con `Text.PlainText`.

Las pruebas usan salidas simuladas, sin ejecutar estas consultas ni tocar
firewalld: `python3 -m unittest discover -s tests/unit -p 'test_firewall.py'`.
