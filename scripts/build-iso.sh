#!/usr/bin/env bash
# Crea tu propia ISO de swayshell: la ISO oficial de instalación (netinst) de Fedora que tú descargaste, más el
# kickstart parcial (config/iso/swayshell.ks) y el contenido de este repositorio (mkksiso, del paquete lorax).
#
# El proyecto no descarga ni publica ninguna ISO: este script se ejecuta en tu equipo, con tu usuario (se
# niega a ejecutarse como root) y no usa la red. La ISO que resulta es para tu uso; no se redistribuye.
#
# La ISO de Fedora solo se usa si, antes de tocarla:
#   1. el archivo CHECKSUM que descargaste junto a ella es un único mensaje firmado (gpgv) con una clave de
#      Fedora del sistema (/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-*-primary, del paquete fedora-gpg-keys);
#   2. ese CHECKSUM firmado da una única suma SHA-256 para esa ISO;
#   3. la ISO tiene exactamente esa suma.
# Si algo falla, termina con error y no deja nada en el directorio de salida.
#
# mkksiso (paquete lorax) corre siempre con --skip-mkefiboot (mkefiboot necesita root antes de lorax 46.3;
# así el resultado es igual con cualquier versión) y con una copia del kickstart llamada
# ks.cfg (escribe inst.ks=hd:LABEL=etiqueta:/ y el nombre del archivo que recibe). Con esa opción no edita la imagen
# EFI, que está donde la arquitectura la deja: en x86_64, solo en la partición 2 añadida tras la ISO (no está
# en el árbol ISO9660); en aarch64, en images/efiboot.img del árbol y sin partición añadida. El script lee esa
# imagen (sfdisk y dd para la partición; xorriso para el árbol), le copia los menús UEFI editados (mtools,
# sin montar nada) y reescribe la ISO con xorriso: -boot_image any replay y después -append_partition 2 en
# x86_64; -map y después replay en aarch64. Vuelve a leer la imagen de la ISO final, en el mismo sitio, y
# comprueba que los menús BIOS y UEFI de la ISO final llevan inst.ks=hd:LABEL. Como esa segunda escritura no
# conserva la suma MD5 implantada (mkksiso la pone en su ISO, no en la final), mkksiso corre con --no-md5sum y
# la suma se implanta (implantisomd5, paquete isomd5sum) en la ISO final, tras el último xorriso y antes de
# comprobar nada; checkisomd5 la verifica sobre ese mismo archivo. Sin ella, la entrada por defecto de los
# menús de Fedora («Test this media & install») no podría comprobar el medio y abortaría. Si no puede
# determinar el formato o algo no coincide, falla sin dejar nada.
#
# Uso:
#   scripts/build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORIO [--keys-dir DIRECTORIO]
#
# --iso        Fedora-Server|Everything-netinst-ARQUITECTURA-VERSION-N.iso, de https://fedoraproject.org/
# --checksum   el archivo ...-CHECKSUM firmado de esa misma versión, de la misma web oficial.
# --output     directorio existente donde se deja swayshell-vX.Y.Z-ARQUITECTURA.iso (no se sobrescribe). Aquí
#              también se trabaja: hacen falta unas cuatro veces el tamaño de la ISO de Fedora libres (el
#              espacio libre no se comprueba: si falta, falla al escribir) y que su sistema de archivos admita
#              enlaces duros (no FAT ni exFAT); los enlaces duros sí se comprueban al empezar.
# --keys-dir   dónde están las claves de Fedora (por defecto /etc/pki/rpm-gpg); solo para las pruebas.
#
# El contenido de swayshell sale de este repositorio clonado: lo confirmado en HEAD, sin cambios pendientes.

# say SPANISH ENGLISH prints one of them: the first of LC_ALL, LC_MESSAGES and LANG that has a value picks it.
say() {
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) printf '%s' "$2" ;;
        *) printf '%s' "$1" ;;
    esac
}

if (( EUID == 0 )); then
    say $'Crea la ISO con un usuario sin privilegios.\n' $'Build the ISO as an unprivileged user.\n' >&2
    exit 1
fi

set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
kickstart=$root/config/iso/swayshell.ks
checksum_bytes=1048576

fail() {
    say "$@" >&2
    printf '\n' >&2
    exit 1
}

need() {
    local tool
    for tool in "$@"; do
        type -P "$tool" > /dev/null ||
            fail "Falta la herramienta $tool." "The tool $tool is missing."
    done
}

# Prints the text a clearsigned file signs, and only if the file is exactly one clearsigned message: a
# second message, or anything after the signature, could be read as signed when it is not.
signed_text() {
    awk '
        /\r/ { failed = 1; exit }
        /^-----BEGIN PGP SIGNED MESSAGE-----$/ && NR > 1 { failed = 1; exit }
        NR == 1 {
            if ($0 != "-----BEGIN PGP SIGNED MESSAGE-----") { failed = 1; exit }
            state = "headers"; next
        }
        state == "headers" { if ($0 ~ /^[[:space:]]*$/) state = "body"; next }
        state == "body" && /^-----BEGIN PGP SIGNATURE-----$/ { state = "signature"; next }
        state == "body" { text[++lines] = $0; next }
        state == "signature" && /^-----END PGP SIGNATURE-----$/ { state = "done"; next }
        state == "signature" { next }
        state == "done" { if ($0 !~ /^[[:space:]]*$/) { failed = 1; exit }; next }
        END {
            if (failed || state != "done") exit 1
            for (i = 1; i <= lines; i++) print text[i]
        }
    ' "$1"
}

# The system keys of Fedora go into a keyring of their own; the signature must be valid for one of them.
verify_checksum_signature() { # KEYS_DIRECTORY CHECKSUM KEYRING
    local key status valid bad
    local -a keys=()
    for key in "$1"/RPM-GPG-KEY-fedora-*-primary; do
        if [[ -f $key && ! -L $key ]]; then
            keys+=("$key")
        fi
    done
    (( ${#keys[@]} > 0 )) ||
        fail "No hay claves de Fedora en $1 (paquete fedora-gpg-keys)." "There are no Fedora keys in $1 (package fedora-gpg-keys)."
    gpg --batch --quiet --import -- "${keys[@]}" 2> /dev/null &&
        gpg --batch --export > "$3" 2> /dev/null && [[ -s $3 ]] ||
        fail 'No se pudo preparar el llavero con las claves de Fedora.' 'Could not prepare the keyring with the Fedora keys.'
    status=$(gpgv --status-fd 1 --keyring "$3" "$2" 2> /dev/null) ||
        fail 'La firma de CHECKSUM no es válida.' 'The CHECKSUM signature is not valid.'
    valid=$(awk '$1 == "[GNUPG:]" && $2 == "VALIDSIG" { n++ } END { print n + 0 }' <<< "$status")
    bad=$(awk '$1 == "[GNUPG:]" && $2 ~ /^(BADSIG|ERRSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|NO_PUBKEY)$/ { n++ } END { print n + 0 }' \
        <<< "$status")
    [[ $valid == 1 && $bad == 0 ]] ||
        fail 'CHECKSUM no está firmado por una clave de Fedora del sistema.' \
            'CHECKSUM is not signed by a Fedora key of the system.'
}

digest_of() { # FILE
    local line
    line=$(sha256sum -- "$1") || fail "No se pudo calcular el SHA-256 de $1." "Could not compute the SHA-256 of $1."
    printf '%s\n' "${line%% *}"
}

# The boot menus that mkksiso edits to add inst.ks=hd:LABEL=...:/NAME, where NAME is the file name of the file
# given to --ks (always ks.cfg here): the ones of the PCs that boot in UEFI (all architectures) and the ones of
# the PCs that boot in BIOS (x86_64 only, from isolinux or from GRUB).
uefi_menus=(EFI/BOOT/grub.cfg EFI/BOOT/BOOT.conf)
bios_menus=(isolinux/isolinux.cfg boot/grub2/grub.cfg)
ks_name=ks.cfg
ks_pattern='inst\.ks=hd:LABEL=([A-Za-z0-9._-]+):/ks\.cfg([[:space:]]|$)'
esp_guid=C12A7328-F81F-11D2-BA4B-00A0C93EC93B # EFI system partition type (GPT)
efi_sector=512
efi_max_sectors=524288 # 256 MiB: far more than any EFI image of Fedora

# Copies one file out of an ISO, without mounting it (xorriso reads the ISO as a regular user). A file that is not
# there is simply not copied: the callers look at what came out.
extract_from_iso() { # ISO PATH DESTINATION
    mkdir -p -- "${3%/*}"
    xorriso -osirrox on -indev "$1" -extract "/$2" "$3" > /dev/null 2>&1 || true
}

# Takes the boot menus out of an ISO into DIRECTORY and checks that each one that exists sends the installer to
# the kickstart, with the same label, and that the UEFI menu (and, on x86_64, a BIOS menu) is there at all. The
# label goes to menu_label (not to a subshell: a failure must stop the build).
menus_label() { # ISO DIRECTORY
    local menu text found=' '
    menu_label=''
    for menu in "${uefi_menus[@]}" "${bios_menus[@]}"; do
        extract_from_iso "$1" "$menu" "$2/$menu"
        [[ -f $2/$menu && ! -L $2/$menu ]] || continue
        text=$(< "$2/$menu")
        [[ $text =~ $ks_pattern ]] ||
            fail "El menú de arranque $menu de la ISO no lleva inst.ks=hd:LABEL: arrancaría sin el kickstart." \
                "The boot menu $menu of the ISO has no inst.ks=hd:LABEL: it would boot without the kickstart."
        [[ -z $menu_label || $menu_label == "${BASH_REMATCH[1]}" ]] ||
            fail "Los menús de arranque de la ISO envían a etiquetas distintas ($menu)." \
                "The boot menus of the ISO point to different labels ($menu)."
        menu_label=${BASH_REMATCH[1]}
        found+="$menu "
    done
    [[ $found == *' EFI/BOOT/grub.cfg '* ]] ||
        fail 'La ISO no tiene el menú de arranque UEFI EFI/BOOT/grub.cfg.' 'The ISO has no UEFI boot menu EFI/BOOT/grub.cfg.'
    if [[ $arch == x86_64 && $found != *' isolinux/isolinux.cfg '* && $found != *' boot/grub2/grub.cfg '* ]]; then
        fail 'La ISO no tiene un menú de arranque BIOS (isolinux/isolinux.cfg o boot/grub2/grub.cfg).' \
            'The ISO has no BIOS boot menu (isolinux/isolinux.cfg or boot/grub2/grub.cfg).'
    fi
}

# Copies partition 2 of an ISO (the EFI image of x86_64, appended after the ISO9660 tree) into DESTINATION. The
# partition table comes from sfdisk (reads a regular file, as a regular user); anything that is not exactly an
# EFI system partition of 512-byte sectors, of a sane size and fully inside the file, stops the build.
efi_partition() { # ISO DESTINATION SUBJECT_ES SUBJECT_EN
    local dump found start size ptype sector
    dump=$(sfdisk --dump -- "$1" 2> /dev/null) ||
        fail "No se pudo leer la tabla de particiones de $1." "Could not read the partition table of $1."
    found=$(awk '
        $1 == "sector-size:" { sector = $2 }
        {
            at = index($0, " : start=")
            if (at == 0) next
            name = substr($0, 1, at - 1)
            if (!match(name, /[0-9]+$/) || substr(name, RSTART) != "2") next
            rest = substr($0, at + 3)
            gsub(/ /, "", rest)
            n = split(rest, parts, ",")
            start = size = ptype = ""
            for (i = 1; i <= n; i++) {
                if (parts[i] ~ /^start=/) start = substr(parts[i], 7)
                if (parts[i] ~ /^size=/) size = substr(parts[i], 6)
                if (parts[i] ~ /^type=/) ptype = substr(parts[i], 6)
            }
            print start, size, ptype, (sector == "" ? 512 : sector)
            exit
        }
    ' <<< "$dump")
    [[ -n $found ]] ||
        fail "$3 no tiene la partición EFI 2 (la imagen de arranque UEFI de x86_64)." \
            "$4 has no EFI partition 2 (the UEFI boot image of x86_64)."
    read -r start size ptype sector <<< "$found"
    if [[ ! $start =~ ^[0-9]+$ || ! $size =~ ^[0-9]+$ || $sector != "$efi_sector" ]] ||
        (( size == 0 || size > efi_max_sectors )); then
        fail "$3 tiene una partición 2 que no se reconoce (inicio, tamaño o sectores)." \
            "$4 has a partition 2 that is not recognised (start, size or sectors)."
    fi
    case ${ptype,,} in
        "${esp_guid,,}"|ef) ;;
        *) fail "La partición 2 de $1 no es una partición de sistema EFI." \
               "Partition 2 of $1 is not an EFI system partition." ;;
    esac
    dd if="$1" of="$2" bs="$efi_sector" skip="$start" count="$size" iflag=fullblock status=none 2> /dev/null ||
        fail "No se pudo leer la partición EFI 2 de $1." "Could not read the EFI partition 2 of $1."
    if [[ ! -f $2 || -L $2 ]] || (( $(stat --format=%s -- "$2") != size * efi_sector )); then
        fail "$3 está truncada: la partición EFI 2 no cabe en el archivo." \
            "$4 is truncated: the EFI partition 2 does not fit in the file."
    fi
}

# Copies the EFI image of an ISO into DESTINATION, from the place where its architecture keeps it: partition 2
# on x86_64 (not in the tree), images/efiboot.img of the tree on aarch64. Both stop the build when it is not there.
efi_image_of() { # ISO DESTINATION SUBJECT_ES SUBJECT_EN
    if [[ $arch == x86_64 ]]; then
        efi_partition "$@"
    else
        extract_from_iso "$1" images/efiboot.img "$2"
        [[ -s $2 && ! -L $2 ]] ||
            fail "$3 no tiene images/efiboot.img." "$4 has no images/efiboot.img."
    fi
    chmod 0644 -- "$2" # writable for mtools; world-readable like the file it replaces inside the ISO
}

usage() {
    fail 'Uso: build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORIO [--keys-dir DIRECTORIO]' \
        'Usage: build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORY [--keys-dir DIRECTORY]'
}

iso='' checksum='' output='' keys_dir=/etc/pki/rpm-gpg
while (( $# )); do
    (( $# >= 2 )) || usage
    case $1 in
        --iso) iso=$2 ;;
        --checksum) checksum=$2 ;;
        --output) output=$2 ;;
        --keys-dir) keys_dir=$2 ;;
        *) usage ;;
    esac
    shift 2
done
[[ -n $iso && -n $checksum && -n $output ]] || usage

need git gzip tr gpg gpgv sha256sum awk stat mktemp head cp chmod ln rm mkdir cmp dd sfdisk mkksiso ksvalidator xorriso \
    mcopy mtype implantisomd5 checkisomd5
[[ -f $iso && ! -L $iso && -f $checksum && ! -L $checksum && -d $output ]] ||
    fail 'La ISO y CHECKSUM deben ser archivos regulares, y la salida un directorio.' \
        'The ISO and CHECKSUM must be regular files, and the output a directory.'
iso_name=${iso##*/}
[[ $iso_name =~ ^Fedora-(Server|Everything)-netinst-(x86_64|aarch64)-([0-9]+)-[0-9]+(\.[0-9]+)*\.iso$ ]] ||
    fail 'La ISO debe ser la netinst oficial de Fedora, edición Server o Everything, con su nombre original.' \
        'The ISO must be the official Fedora netinst, Server or Everything edition, with its original name.'
arch=${BASH_REMATCH[2]}
fedora=${BASH_REMATCH[3]}

version=$(tr -d '[:space:]' < "$root/VERSION")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
    fail 'VERSION no contiene un número X.Y.Z.' 'VERSION does not hold an X.Y.Z number.'
archive=swayshell-v$version.tar.gz
final=$output/swayshell-v$version-$arch.iso
[[ ! -e $final && ! -L $final ]] ||
    fail "Ya existe $final; no se sobrescribe." "$final already exists; it is not overwritten."
[[ -z $(git -C "$root" status --porcelain --untracked-files=no) ]] ||
    fail 'El repositorio tiene cambios sin confirmar: la ISO solo lleva lo confirmado en HEAD.' \
        'The repository has uncommitted changes: the ISO only carries what is committed in HEAD.'
[[ -f $kickstart ]] || fail 'Falta config/iso/swayshell.ks.' 'config/iso/swayshell.ks is missing.'

# The work directory is in the output directory, not in /tmp (a RAM disk on most systems): the copy of the ISO,
# what mkksiso extracts and the two ISOs it builds need about four times the size of the Fedora ISO. It is on
# the same filesystem as the result, so the result is published from it without a second copy.
work=$(mktemp -d -p "$output" .swayshell-iso.XXXXXX) ||
    fail "No se pudo crear un directorio de trabajo en $output." "Could not create a work directory in $output."
trap 'rm -rf -- "$work"' EXIT
export TMPDIR=$work
mkdir -m 0700 -- "$work/gnupg"
export GNUPGHOME=$work/gnupg

# The result is published with a hard link at the very end: a filesystem without them (FAT or exFAT, as on a
# USB stick) would fail after all the work, so it is tried now, in the work directory, before anything is used.
: > "$work/linktest"
ln -- "$work/linktest" "$work/linktest.link" ||
    fail "El sistema de archivos de $output no admite enlaces duros (¿FAT o exFAT?): usa otro directorio con --output." \
        "The filesystem of $output does not support hard links (FAT or exFAT?): use another directory with --output."
rm -f -- "$work/linktest" "$work/linktest.link"

# mkksiso writes inst.ks=hd:LABEL=...:/NAME with the file name of what it gets in --ks, so the kickstart goes in
# a private copy with a fixed name; the copy is what is validated and what mkksiso reads.
cp -- "$kickstart" "$work/$ks_name" ||
    fail 'No se pudo copiar el kickstart.' 'Could not copy the kickstart.'
ksvalidator -v "F$fedora" "$work/$ks_name" > /dev/null ||
    fail 'El kickstart no es válido.' 'The kickstart is not valid.'

# 1-3. The signed CHECKSUM, then the ISO: nothing is used before its signature and its sum are right. Both
# are private copies, read once: the size limit, the signature, the sum and mkksiso all see the same bytes.
head -c $((checksum_bytes + 1)) < "$checksum" > "$work/CHECKSUM" ||
    fail 'No se pudo leer CHECKSUM.' 'Could not read CHECKSUM.'
(( $(stat --format=%s -- "$work/CHECKSUM") <= checksum_bytes )) ||
    fail 'CHECKSUM es demasiado grande para ser el archivo de Fedora.' 'CHECKSUM is too large to be the Fedora file.'
verify_checksum_signature "$keys_dir" "$work/CHECKSUM" "$work/fedora.gpg"
text=$(signed_text "$work/CHECKSUM") ||
    fail 'CHECKSUM no es un único mensaje firmado.' 'CHECKSUM is not a single signed message.'
matches=0 signed_digest=''
while IFS= read -r line; do
    if [[ $line =~ ^SHA256\ \((.+)\)\ =\ ([0-9a-f]{64})$ && ${BASH_REMATCH[1]} == "$iso_name" ]]; then
        matches=$((matches + 1))
        signed_digest=${BASH_REMATCH[2]}
    fi
done <<< "$text"
[[ $matches == 1 ]] ||
    fail "El CHECKSUM firmado no tiene una única suma para $iso_name." \
        "The signed CHECKSUM does not hold a single sum for $iso_name."
cp --reflink=auto -- "$iso" "$work/$iso_name" ||
    fail 'No se pudo copiar la ISO al directorio de trabajo.' 'Could not copy the ISO to the work directory.'
[[ $(digest_of "$work/$iso_name") == "$signed_digest" ]] ||
    fail 'La ISO no tiene el SHA-256 del CHECKSUM firmado: no se usa.' \
        'The ISO does not have the SHA-256 of the signed CHECKSUM: it is not used.'

# The content of swayshell: the committed tree of this clone, with the sum of the archive next to it.
git -C "$root" archive --format=tar --prefix=swayshell/ HEAD | gzip -n > "$work/$archive" ||
    fail 'No se pudo crear el tarball desde el repositorio.' 'Could not create the tarball from the repository.'
(cd -- "$work" && sha256sum -- "$archive" > SHA256SUMS)

# The kickstart (the private copy ks.cfg) and the two files go to the root of the medium, where %post reads them.
# mkefiboot needs root before lorax 46.3 and does not from that version on, so mkksiso is always told to skip it:
# the result is the same with any version. It edits the boot menus of the ISO tree but leaves the EFI image
# (partition 2 on x86_64, images/efiboot.img on aarch64) as it was.
# It is told not to implant the MD5 sum either: the ISO is written again below, which would not keep it.
mkksiso --skip-mkefiboot --no-md5sum --ks "$work/$ks_name" --add "$work/$archive" --add "$work/SHA256SUMS" \
    "$work/$iso_name" "$work/swayshell.iso" ||
    fail 'mkksiso no pudo crear la ISO.' 'mkksiso could not build the ISO.'
[[ -s $work/swayshell.iso ]] || fail 'mkksiso dejó una ISO vacía.' 'mkksiso left an empty ISO.'

# Every boot menu of the ISO must send the installer to the kickstart (BIOS and UEFI); then the two UEFI menus go
# into the EFI image (a FAT image: mtools writes into it without mounting it) and the ISO is written again.
# x86_64: the image is partition 2, so xorriso replays the boot records first and appends the partition after
# that (a later -append_partition 2 overrides the one that replay restores). aarch64: the image is the file
# images/efiboot.img of the tree and there is no appended partition: -map goes before the replay, which has to
# come after the changes to the files. The result is read again from the same place and checked, so a PC that
# boots in UEFI cannot install plain Fedora without anybody noticing.
menus_label "$work/swayshell.iso" "$work/menus"
label=$menu_label
efi_image_of "$work/swayshell.iso" "$work/efiboot.img" 'La ISO' 'The ISO'
# mtools reads three configuration files: /etc/mtools.conf, ~/.mtoolsrc and the one that $MTOOLSRC names (init.c).
# MTOOLSRC=/dev/null only replaces the third, so mcopy and mtype also run with HOME pointing to an empty directory
# of the work directory: the ~/.mtoolsrc of the user is never read. MTOOLS_SKIP_CHECK=1 stops mtools from refusing
# an image whose sectors are not a multiple of those of a track, which Fedora does not promise of its EFI image.
mtools_home=$work/mtools-home
mkdir -m 0700 -- "$mtools_home" ||
    fail "No se pudo crear $mtools_home." "Could not create $mtools_home."
export MTOOLS_SKIP_CHECK=1 MTOOLSRC=/dev/null
for menu in "${uefi_menus[@]}"; do
    [[ -f $work/menus/$menu ]] || continue
    HOME=$mtools_home mcopy -o -i "$work/efiboot.img" "$work/menus/$menu" "::$menu" ||
        fail "No se pudo copiar $menu a la imagen EFI." "Could not copy $menu into the EFI image."
done
if [[ $arch == x86_64 ]]; then
    xorriso -indev "$work/swayshell.iso" -outdev "$work/final.iso" -boot_image any replay -volid "$label" \
        -append_partition 2 "$esp_guid" "$work/efiboot.img" > /dev/null ||
        fail 'xorriso no pudo escribir la ISO con la imagen EFI.' 'xorriso could not write the ISO with the EFI image.'
else
    xorriso -indev "$work/swayshell.iso" -outdev "$work/final.iso" -map "$work/efiboot.img" /images/efiboot.img \
        -boot_image any replay -volid "$label" > /dev/null ||
        fail 'xorriso no pudo escribir la ISO con la imagen EFI.' 'xorriso could not write the ISO with the EFI image.'
fi
[[ -s $work/final.iso ]] || fail 'xorriso dejó una ISO vacía.' 'xorriso left an empty ISO.'

# The last xorriso is done: the MD5 sum that the media check of the default boot entry (rd.live.check) reads goes
# in now, in the file that is published, and nothing writes the ISO again after this.
implantisomd5 --force "$work/final.iso" > /dev/null ||
    fail 'implantisomd5 no pudo implantar la suma MD5 en la ISO final.' \
        'implantisomd5 could not implant the MD5 sum in the final ISO.'

menus_label "$work/final.iso" "$work/final-menus"
[[ $menu_label == "$label" ]] ||
    fail 'La ISO final cambió la etiqueta de los menús.' 'The final ISO changed the label of the menus.'
efi_image_of "$work/final.iso" "$work/final-efiboot.img" 'La ISO final' 'The final ISO'
cmp -s -- "$work/efiboot.img" "$work/final-efiboot.img" ||
    fail 'La ISO final no lleva la imagen EFI editada.' 'The final ISO does not carry the edited EFI image.'
for menu in "${uefi_menus[@]}"; do
    [[ -f $work/final-menus/$menu ]] || continue
    [[ $(HOME=$mtools_home mtype -i "$work/final-efiboot.img" "::$menu" 2> /dev/null) == "$(< "$work/final-menus/$menu")" ]] ||
        fail "La imagen EFI de la ISO final no lleva el menú $menu con inst.ks." \
            "The EFI image of the final ISO does not carry the $menu menu with inst.ks."
done

# The media check of the default boot entry must pass on this very file. checkisomd5 reads the terminal when it has
# one (it turns off the echo and Ctrl-C, and Esc cancels it with exit code 2), so it gets /dev/null as its input.
checkisomd5 "$work/final.iso" < /dev/null > /dev/null 2>&1 ||
    fail 'checkisomd5 no confirma la suma MD5 de la ISO final (se ejecuta sin terminal: la suma falta, no coincide o la comprobación no terminó).' \
        'checkisomd5 does not confirm the MD5 sum of the final ISO (it runs without terminal input: the sum is missing, wrong, or the check did not finish).'

# Published without overwriting anything: ln fails if the name appeared while the ISO was being built.
chmod 0600 -- "$work/final.iso"
ln -- "$work/final.iso" "$final" ||
    fail "No se pudo crear $final (¿ya existe?); no se sobrescribe." \
        "Could not create $final (does it exist already?); it is not overwritten."
printf '%s\n' "$final"
