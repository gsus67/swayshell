# swayshell: kickstart PARCIAL para la ISO instaladora (instalador de Fedora más swayshell).
#
# Es parcial a propósito: Anaconda sigue preguntando el idioma, el disco y la cuenta de usuario.
# Aquí no hay contraseñas (ni de root ni de usuario), ni claves SSH, ni órdenes sobre discos o
# particiones, ni nada que desactive SELinux o el cortafuegos. Lo comprueba
# tests/unit/test_iso_kickstart.py.
#
# Solo se usan los repositorios oficiales de Fedora (el de la versión, como origen de la instalación,
# y updates), por HTTPS y con el metalink oficial de Fedora. Anaconda no comprueba las firmas GPG de
# los paquetes al instalar: lo que protege es HTTPS más ese metalink. No hay repositorios de
# terceros. SSH queda cerrado: ni puerto abierto en el cortafuegos ni sshd activo.
#
# %post no usa la red: la ISO lleva el tarball de swayshell (del repositorio) y su SHA256SUMS (se añaden al
# construirla; en el soporte quedan en la raíz). Los paquetes se instalan por la red desde los
# repositorios oficiales de Fedora. swayshell se instala por usuario en su primer inicio de sesión
# (config/iso/swayshell-primer-inicio.sh), porque install.sh no puede ejecutarse como root.

# SELinux y cortafuegos quedan activos. SSH no se abre: con «firewall --enabled» Anaconda deja el
# servicio ssh permitido por defecto, así que se quita, y sshd (que trae @core) queda desactivado.
# Quien quiera acceso remoto lo activa después, a propósito.
selinux --enforcing
firewall --enabled --remove-service=ssh
services --disabled=sshd

# Origen de la instalación y repositorios: solo los oficiales de Fedora. «url --metalink» es el
# repositorio base (el de la netinst, que no lleva paquetes en el soporte) y «repo» solo añade las
# actualizaciones; Anaconda sustituye $releasever y $basearch.
url --metalink=https://mirrors.fedoraproject.org/metalink?repo=fedora-$releasever&arch=$basearch
repo --name=updates --metalink=https://mirrors.fedoraproject.org/metalink?repo=updates-released-f$releasever&arch=$basearch

# Solo lo que scripts/install.sh exige (quickshell, sway, swaybg, foot, python3, python3-gobject-base,
# glib2, papirus-icon-theme y tumbler) y lo que ya figura en su tabla de paquetes para que el
# sistema arranque en red y con privilegios por sudo y Polkit. Sin gestor de sesión: se entra
# por la terminal (tty1) y swayshell lo ofrece al iniciar sesión.
%packages
@core
quickshell
sway
swaybg
foot
python3
python3-gobject-base
glib2
papirus-icon-theme
tumbler
sudo
polkit
firewalld
NetworkManager
%end

# Copia el tarball de la ISO al sistema instalado y lo comprueba. Se ejecuta en el entorno del
# instalador (--nochroot) y sin red. No ejecuta nada del tarball: solo extrae dos archivos
# tras comprobar su SHA-256 (el bootstrap vuelve a comprobarlo antes de instalar).
%post --nochroot --erroronfail --interpreter=/usr/bin/bash
set -eu
umask 022
media=/run/install/repo
root=${ANA_INSTALL_PATH:-/mnt/sysroot}
destination=$root/usr/share/swayshell

fail() {
    printf 'swayshell: %s\n' "$1" >&2
    exit 1
}

# El instalador monta el soporte en $media al arrancar desde la ISO; no se da por hecho que esté ahí.
[ -d "$media" ] || fail "no se encontró el soporte de la ISO en $media (¿se arrancó desde la ISO de swayshell?)"
[ -d "$root" ] || fail "no se encontró el sistema instalado en $root"

set -- "$media"/swayshell-*.tar.gz
[ "$#" -eq 1 ] && [ -f "$1" ] || fail 'falta el tarball del repositorio en la ISO, o hay más de uno'
tarball=$1
archive=${tarball##*/}
[ -f "$media/SHA256SUMS" ] || fail 'falta SHA256SUMS en la ISO'

install -d -m 0755 "$destination"
install -m 0644 "$tarball" "$destination/$archive"
install -m 0644 "$media/SHA256SUMS" "$destination/SHA256SUMS"

# Misma lectura que scripts/bootstrap.sh: una sola línea para el tarball y un SHA-256 válido.
digest=
while read -r actual name extra || [ -n "$actual$name$extra" ]; do
    if [ "$name" = "$archive" ] || [ "$name" = "*$archive" ]; then
        [ -z "$digest" ] || fail 'SHA-256 duplicado para el tarball'
        [ -z "$extra" ] || fail 'SHA-256 malformado para el tarball'
        digest=$actual
    fi
done < "$destination/SHA256SUMS"
[ "${#digest}" -eq 64 ] || fail 'falta el SHA-256 del tarball, o no tiene 64 dígitos'
case $digest in
    *[!0123456789abcdefABCDEF]*) fail 'el SHA-256 del tarball no es hexadecimal' ;;
esac
(cd -- "$destination" && printf '%s  %s\n' "$digest" "$archive" | sha256sum --check --status) ||
    fail 'el SHA-256 del tarball no coincide'

# Extrae un solo archivo del tarball ya comprobado: extract_member MIEMBRO MODO DESTINO.
extract_member() {
    if ! tar --extract --gzip --to-stdout --file "$destination/$archive" "swayshell/$1" > "$3.part"; then
        rm -f -- "$3.part"
        fail "no se pudo extraer $1 del tarball"
    fi
    [ -s "$3.part" ] || fail "el tarball no contiene $1"
    install -m "$2" "$3.part" "$3"
    rm -f -- "$3.part"
}
install -d -m 0755 "$root/etc/profile.d"
extract_member scripts/bootstrap.sh 0755 "$destination/bootstrap.sh"
extract_member config/iso/swayshell-primer-inicio.sh 0644 "$root/etc/profile.d/swayshell-primer-inicio.sh"
%end

# Etiquetas de SELinux de lo que acaba de copiarse (ya dentro del sistema instalado).
%post --erroronfail
restorecon -R /usr/share/swayshell /etc/profile.d/swayshell-primer-inicio.sh
%end
