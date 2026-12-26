"""scripts/build-iso.sh: la ISO de Fedora que descarga el usuario solo se usa firmada y con su suma comprobada.

Las pruebas copian el script a un árbol temporal (con su VERSION y un kickstart de prueba) y ponen programas
falsos (git, gpg, gpgv, ksvalidator, mkksiso) como único PATH, junto a unas pocas herramientas reales: nada toca
la red ni las herramientas reales. Las claves, las sumas y las firmas son inventadas y solo viven en ese árbol.
"""
import gzip
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SCRIPT = ROOT / "scripts" / "build-iso.sh"
BASH = shutil.which("bash") or "/bin/bash"

ISO_NAME = "Fedora-Server-netinst-x86_64-43-1.6.iso"
CHECKSUM_NAME = "Fedora-Server-43-1.6-x86_64-CHECKSUM"
ISO_BYTES = b"fedora-iso-fixture"
ISO_SHA256 = hashlib.sha256(ISO_BYTES).hexdigest()
OTHER_SHA256 = hashlib.sha256(b"other").hexdigest()
VERSION = "1.2.3"
ARCHIVE = f"swayshell-v{VERSION}.tar.gz"
FINAL_NAME = f"swayshell-v{VERSION}-x86_64.iso"
TAR_BYTES = b"tar-fixture"

# Herramientas reales que el script y los programas falsos necesitan: el PATH de las pruebas solo tiene estas.
REAL_TOOLS = (
    "bash", "awk", "sha256sum", "stat", "mktemp", "rm", "mkdir", "dirname", "cat", "cp", "truncate", "gzip", "tr",
    "head", "chmod", "ln", "cmp", "dd", "readlink",
)

# The fake ISOs follow what lorax does (src/pylorax/cmdline/mkksiso.py and the x86/aarch64 templates):
# - mkksiso writes inst.ks=hd:LABEL=<label>:/<basename of the file given to --ks> into the boot menus.
# - x86_64: the EFI image (a FAT image) is ONLY partition 2 appended after the ISO9660 tree: the fake ISO is 40960
#   bytes (sectors 0 to 79: the system area, then partition 1 with the ISO9660 tree from sector 64) followed by the
#   4096 bytes of that partition (sectors 80 to 87); the tree has no images/efiboot.img.
# - aarch64: the EFI image is the file images/efiboot.img of the tree and the fake ISO has no partition.
# The tree of files of an ISO lives in $FIX/tree.NAME (NAME is the file name of the ISO). The fake FAT image is a
# list of records `@@ PATH`, the text, `@@END`, padded with NUL up to 4096 bytes: mcopy adds one, mtype reads the last.
CFG_OLD = "linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=Fedora-S-dvd-x86_64-43 quiet\n"
LABEL = "Fedora-S-dvd-x86_64-43"
CFG_KS_TEMPLATE = f"linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL={LABEL} inst.ks=hd:LABEL={LABEL}:/@KS@ quiet\n"
CFG_KS = CFG_KS_TEMPLATE.replace("@KS@", "ks.cfg")
GUID = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
IMAGE_BYTES = 4096
PARTITION_AT = 40960  # byte where partition 2 starts in a fake x86_64 ISO (sector 80 of 512 bytes)
UEFI_MENUS = ("EFI/BOOT/grub.cfg", "EFI/BOOT/BOOT.conf")
BIOS_MENUS = ("isolinux/isolinux.cfg", "boot/grub2/grub.cfg")

SIGNED_TEMPLATE = (
    "-----BEGIN PGP SIGNED MESSAGE-----\n"
    "Hash: SHA256\n"
    "\n"
    "{body}"
    "-----BEGIN PGP SIGNATURE-----\n"
    "\n"
    "c2lnbmF0dXJlLWZpeHR1cmU=\n"
    "-----END PGP SIGNATURE-----\n"
)

GIT = r"""
printf 'git %s\n' "$*" >> "$LOG"
if [[ $1 == -C ]]; then shift 2; fi
case $1 in
    status) cat "$FIX/git_status" ;;
    archive)
        [[ ! -f $FIX/archive_rc ]] || exit "$(< "$FIX/archive_rc")"
        printf 'tar-fixture'
        ;;
    *) exit 2 ;;
esac
"""
GPG = r"""
printf 'gpg %s\n' "$*" >> "$LOG"
case " $* " in
    *" --import "*)
        printf 'env GNUPGHOME=%s\n' "$GNUPGHOME" >> "$LOG"
        [[ ! -f $FIX/import_rc ]] || exit "$(< "$FIX/import_rc")"
        ;;
    *" --export "*) [[ -f $FIX/export_empty ]] || printf 'keyring' ;;
    *) exit 2 ;;
esac
"""
GPGV = r"""
printf 'gpgv %s\n' "$*" >> "$LOG"
printf 'env GNUPGHOME=%s\n' "$GNUPGHOME" >> "$LOG"
cp -- "${*: -1}" "$FIX/seen_checksum"
cat "$FIX/status"
exit "$(< "$FIX/gpgv_rc")"
"""
KSVALIDATOR = r"""
printf 'ksvalidator %s\n' "$*" >> "$LOG"
exit "$(< "$FIX/ks_rc")"
"""
# mkksiso without --skip-mkefiboot fails like mkefiboot of a lorax before 46.3 does for a user without root (from
# 46.3 on it needs no root; the script always passes the option so that the result is the same). With it, it
# builds a tree of boot menus (every one of them with inst.ks unless the test says otherwise: $FIX/menu/NAME
# holds another text, or DROP to leave the menu out) and an EFI image whose menus are the old ones, without
# inst.ks.
MKKSISO = r"""
printf 'mkksiso %s\n' "$*" >> "$LOG"
printf 'env TMPDIR=%s\n' "$TMPDIR" >> "$LOG"
args=("$@")
# Like its argparse: an option it does not know is an error (the last two arguments are the ISOs).
for ((i = 0; i < ${#args[@]} - 2; i++)); do
    case ${args[i]} in
        --ks|--add) i=$((i + 1)) ;;
        --skip-mkefiboot|--no-md5sum) ;;
        *) printf 'mkksiso: error: unrecognized arguments: %s\n' "${args[i]}" >&2; exit 2 ;;
    esac
done
skip=no nomd5=no ks=''
for ((i = 0; i < ${#args[@]}; i++)); do
    [[ ${args[i]} != --skip-mkefiboot ]] || skip=yes
    [[ ${args[i]} != --no-md5sum ]] || nomd5=yes
    [[ ${args[i]} != --ks ]] || ks=${args[i + 1]}
    [[ ${args[i]} == --add ]] || continue
    case ${args[i + 1]} in
        */SHA256SUMS) cp -- "${args[i + 1]}" "$FIX/seen_sums" ;;
        *.tar.gz) cp -- "${args[i + 1]}" "$FIX/seen_tarball" ;;
    esac
done
in=${*: -2:1}
out=${*: -1}
[[ -z ${SWAP_ORIGINAL:-} ]] || printf swapped > "$SWAP_ORIGINAL"
[[ -z ${RACE:-} ]] || printf mine > "$RACE"
sum=$(sha256sum -- "$in")
printf '%s' "${sum%% *}" > "$FIX/seen_iso_sha"
if [[ $skip != yes ]]; then printf 'mkefiboot: root is needed\n' >&2; exit 1; fi
# Like mkksiso: the menus name the file by its basename, whatever the path of the file was.
[[ -f $ks ]] || exit 1
ks_name=${ks##*/}
cp -- "$ks" "$FIX/seen_ks"
printf '%s' "$ks_name" > "$FIX/seen_ks_name"
case ${in##*/} in *-aarch64-*) arch=aarch64 ;; *) arch=x86_64 ;; esac
printf '%s' "$arch" > "$FIX/arch"
tree=$FIX/tree.${out##*/}
rm -rf -- "$tree"
for menu in EFI/BOOT/grub.cfg EFI/BOOT/BOOT.conf isolinux/isolinux.cfg boot/grub2/grub.cfg; do
    text=$(< "$FIX/cfg_ks")
    [[ ! -f $FIX/menu/${menu//\//_} ]] || text=$(< "$FIX/menu/${menu//\//_}")
    [[ $text != DROP ]] || continue
    text=${text//@KS@/$ks_name}
    mkdir -p -- "$tree/${menu%/*}"
    printf '%s\n' "$text" > "$tree/$menu"
done
# The EFI image, with the old menus (no inst.ks): a FAT image of 4096 bytes.
image=''
for old in grub.cfg BOOT.conf; do image+="@@ EFI/BOOT/$old"$'\n'"$(< "$FIX/cfg_old")"$'\n@@END\n'; done
printf '%s' "$image" > "$FIX/orig_image"
truncate -s 4096 "$FIX/orig_image"
if [[ -f $FIX/mk_size ]]; then truncate -s "$(< "$FIX/mk_size")" "$out"; else printf built > "$out"; fi
if [[ ! -f $FIX/mk_size && ! -f $FIX/no_efiboot ]]; then
    if [[ $arch == x86_64 ]]; then
        truncate -s 40960 "$out"
        cat -- "$FIX/orig_image" >> "$out"
    else
        mkdir -p -- "$tree/images"
        cp -- "$FIX/orig_image" "$tree/images/efiboot.img"
    fi
fi
# Like mkksiso, it implants the MD5 sum in the ISO it writes (ImplantMD5) unless it is told --no-md5sum.
rm -f -- "$FIX/md5.${out##*/}"
if [[ $nomd5 != yes && -f $out ]]; then
    sum=$(sha256sum -- "$out")
    printf '%s' "${sum%% *}" > "$FIX/md5.${out##*/}"
fi
exit "$(< "$FIX/mk_rc")"
"""
# sfdisk --dump of a fake ISO: an ISO of 45056 bytes (x86_64 with its appended partition) has a partition 2; one of
# any other size has only the partition 1. Like a real hybrid ISO, partition 1 starts after the first-lba (sector 64,
# 16 sectors long) and partition 2 comes right behind it (sector 80, 8 sectors long). Fixtures change what is printed:
# sfdisk_fail, part_type, part_sector, part_start and part_size (in sectors).
SFDISK = r"""
printf 'sfdisk %s\n' "$*" >> "$LOG"
[[ $# == 3 && $1 == --dump && $2 == -- && -f $3 ]] || exit 1
[[ ! -f $FIX/sfdisk_fail ]] || exit 1
iso=$3
sector=512 type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B start=80 size=8
[[ ! -f $FIX/part_sector ]] || sector=$(< "$FIX/part_sector")
[[ ! -f $FIX/part_type ]] || type=$(< "$FIX/part_type")
[[ ! -f $FIX/part_start ]] || start=$(< "$FIX/part_start")
[[ ! -f $FIX/part_size ]] || size=$(< "$FIX/part_size")
printf 'label: gpt\nlabel-id: 00000000-0000-0000-0000-000000000000\ndevice: %s\nunit: sectors\n' "$iso"
printf 'first-lba: 34\nlast-lba: 87\nsector-size: %s\n\n' "$sector"
printf '%s1 : start=%12d, size=%12d, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7, uuid=A, name="ISO9660"\n' "$iso" 64 16
if (( $(stat --format=%s -- "$iso") == 45056 )); then
    printf '%s2 : start=%12d, size=%12d, type=%s, uuid=B, name="Appended2"\n' "$iso" "$start" "$size" "$type"
fi
"""
# An ISO is a file; what is inside its ISO9660 tree lives in $FIX/tree.NAME (NAME is the file name of the ISO). On
# x86_64 the EFI image is NOT in that tree: it is the partition appended after the first 40960 bytes of the file.
XORRISO = r"""
printf 'xorriso %s\n' "$*" >> "$LOG"
args=("$@")
in='' out='' extract='' dest='' replay=no volid='' map_src='' map_dst='' part='' part_file=''
replay_at=-1 map_at=-1 append_at=-1
i=0
while ((i < ${#args[@]})); do
    case ${args[i]} in
        -osirrox) i=$((i + 2)) ;;
        -indev) in=${args[i + 1]}; i=$((i + 2)) ;;
        -outdev) out=${args[i + 1]}; i=$((i + 2)) ;;
        -extract) extract=${args[i + 1]}; dest=${args[i + 2]}; i=$((i + 3)) ;;
        -boot_image)
            if [[ ${args[i + 1]} == any && ${args[i + 2]} == replay ]]; then replay=yes; replay_at=$i; fi
            i=$((i + 3)) ;;
        -volid) volid=${args[i + 1]}; i=$((i + 2)) ;;
        -map) map_src=${args[i + 1]}; map_dst=${args[i + 2]}; map_at=$i; i=$((i + 3)) ;;
        -append_partition)
            part="${args[i + 1]} ${args[i + 2]}"; part_file=${args[i + 3]}; append_at=$i; i=$((i + 4)) ;;
        *) printf 'xorriso: unknown argument %s\n' "${args[i]}" >&2; exit 1 ;;
    esac
done
tree=$FIX/tree.${in##*/}
# Reads the tree of the ISO only: partition 2 of an x86_64 ISO is not in it.
if [[ -n $extract ]]; then
    [[ -f $tree$extract ]] || exit 1
    mkdir -p -- "${dest%/*}"
    cp -- "$tree$extract" "$dest"
    exit 0
fi
[[ ! -f $FIX/xorriso_fail ]] || exit 1
# Without replay the boot records are lost; the label must be given.
[[ $replay == yes && $volid == "$(< "$FIX/volid")" && -n $out ]] || exit 1
new=$FIX/tree.${out##*/}
rm -rf -- "$new"
cp -r -- "$tree" "$new"
arch=$(< "$FIX/arch")
if [[ $arch == x86_64 ]]; then
    # The image is partition 2: replay first (it would restore the old partition), then the partition, which
    # overrides it. There is no image in the tree to map and no other partition number.
    [[ -z $map_src && $part == "2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B" && -f $part_file ]] || exit 1
    (( replay_at >= 0 && replay_at < append_at )) || exit 1
    printf final > "$out"
    truncate -s 40960 "$out"
    if [[ ! -f $FIX/xorriso_skip_map ]]; then
        if [[ -f $FIX/xorriso_old_part ]]; then cat -- "$FIX/orig_image" >> "$out"; else cat -- "$part_file" >> "$out"; fi
    fi
else
    # The image is a file of the tree and there is no appended partition: -map goes before the replay.
    [[ -z $part && $map_dst == /images/efiboot.img && -f $map_src ]] || exit 1
    (( map_at >= 0 && map_at < replay_at )) || exit 1
    if [[ ! -f $FIX/xorriso_skip_map ]]; then
        mkdir -p -- "$new/images"
        cp -- "$map_src" "$new/images/efiboot.img"
    fi
    printf final > "$out"
fi
# A new ISO does not carry the MD5 sum implanted in the one it was made from (the sum is not part of the tree, nor
# of the boot records that replay restores): whoever wants it implants it again.
rm -f -- "$FIX/md5.${out##*/}"
if [[ -f $FIX/xorriso_old_menu ]]; then cp -- "$FIX/cfg_old" "$new/EFI/BOOT/grub.cfg"; fi
"""
# implantisomd5 and checkisomd5 (package isomd5sum). The mark that implantisomd5 writes inside an ISO is, here, the
# SHA-256 of the file as it was when it was implanted, in $FIX/md5.NAME: a file written again has no mark (NA) and a
# changed one has an old mark (FAIL). checkisomd5 exits 0 only if the mark is there and is right; it exits 1 in
# both other cases, as the real one does. Fixtures: implant_fail (it fails), implant_noop (it succeeds and
# implants nothing) and implant_stale (it implants the sum of other bytes). The real checkisomd5 reads the terminal
# when its input is one (no echo, no Ctrl-C, and Esc cancels it with exit code 2): the fake takes the same exit 2
# unless its input is /dev/null, and notes what its input was in $FIX/checkisomd5_stdin.
IMPLANTISOMD5 = r"""
printf 'implantisomd5 %s\n' "$*" >> "$LOG"
[[ $# == 2 && $1 == --force && -f $2 && ! -L $2 ]] || exit 2
[[ ! -f $FIX/implant_fail ]] || exit 1
[[ -s $2 ]] || exit 1
[[ ! -f $FIX/implant_noop ]] || exit 0
sum=$(sha256sum -- "$2")
[[ ! -f $FIX/implant_stale ]] || sum=stale
printf '%s' "${sum%% *}" > "$FIX/md5.${2##*/}"
"""
CHECKISOMD5 = r"""
printf 'checkisomd5 %s\n' "$*" >> "$LOG"
stdin=$(readlink -- /proc/self/fd/0)
printf '%s\n' "$stdin" >> "$FIX/checkisomd5_stdin"
[[ $stdin == /dev/null ]] || exit 2
[[ $# == 1 && -f $1 && ! -L $1 ]] || exit 2
[[ -f $FIX/md5.${1##*/} ]] || exit 1
sum=$(sha256sum -- "$1")
[[ $(< "$FIX/md5.${1##*/}") == "${sum%% *}" ]] || exit 1
"""
# The FAT image is a list of records (`@@ PATH`, the text, `@@END`) padded with NUL up to 4096 bytes.
# mtools reads /etc/mtools.conf, ~/.mtoolsrc and, as a third file, $MTOOLSRC (so MTOOLSRC=/dev/null does not leave
# out ~/.mtoolsrc), and stops on an image whose total sectors are not a multiple of those of a track unless
# MTOOLS_SKIP_CHECK=1 (init.c): the fakes record what they were given and, like the real ones with a configuration
# of the user, refuse to work unless the script has fixed all three: they fail if $HOME/.mtoolsrc exists.
MTOOLS_ENV = r"""
printf '%s %s %s %s\n' "$1" "${MTOOLS_SKIP_CHECK-unset}" "${MTOOLSRC-unset}" "${HOME-unset}" >> "$FIX/mtools_env"
[[ ${MTOOLS_SKIP_CHECK-} == 1 && ${MTOOLSRC-} == /dev/null ]] || exit 1
[[ -d ${HOME-} && ! -e $HOME/.mtoolsrc ]] || exit 1
"""
MCOPY = r"""
printf 'mcopy %s\n' "$*" >> "$LOG"
set -- mcopy "$@"
""" + MTOOLS_ENV + r"""
shift
[[ $# == 5 && $1 == -o && $2 == -i && $5 == ::* && -f $3 && -f $4 ]] || exit 1
[[ ! -f $FIX/mcopy_fail ]] || exit 1
[[ ! -f $FIX/mcopy_noop ]] || exit 0
dst=${5#::}
body=$(tr -d '\0' < "$3"; printf x)
body=${body%x}
text=$(cat -- "$4"; printf x)
text=${text%x}
body+="@@ $dst"$'\n'"$text"$'@@END\n'
printf '%s' "$body" > "$3.new"
truncate -s 4096 "$3.new"
cat -- "$3.new" > "$3"
rm -f -- "$3.new"
"""
MTYPE = r"""
printf 'mtype %s\n' "$*" >> "$LOG"
set -- mtype "$@"
""" + MTOOLS_ENV + r"""
shift
[[ $# == 3 && $1 == -i && $3 == ::* && -f $2 ]] || exit 1
tr -d '\0' < "$2" | awk -v want="@@ ${3#::}" '
    $0 == want { cur = 1; text = ""; next }
    cur && $0 == "@@END" { cur = 0; found = text; has = 1; next }
    cur { text = text $0 "\n" }
    END { if (!has) exit 1; printf "%s", found }
'
"""


def signed(body):
    return SIGNED_TEMPLATE.format(body=body)


def checksum_text(name=ISO_NAME, digest=ISO_SHA256):
    return signed(f"# {name}: 18 bytes (SHA256)\nSHA256 ({name}) = {digest}\n")


FAKE_FINGERPRINT = "0123456789ABCDEF" * 2 + "01234567"  # made-up 40-digit fingerprint of the test signer


def validsig(fingerprint=FAKE_FINGERPRINT):
    return f"[GNUPG:] VALIDSIG {fingerprint} 2025-01-01 1700000000 0 4 0 1 10 01 {fingerprint}\n"


@unittest.skipIf(os.geteuid() == 0, "build-iso.sh se niega a ejecutarse como root")
class IsoBuildCase(unittest.TestCase):
    ARCH = "x86_64"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="iso-build-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.tree = self.tmp / "tree"
        (self.tree / "scripts").mkdir(parents=True)
        (self.tree / "config" / "iso").mkdir(parents=True)
        shutil.copy2(SCRIPT, self.tree / "scripts" / "build-iso.sh")
        self.script = self.tree / "scripts" / "build-iso.sh"
        self.kickstart = self.tree / "config" / "iso" / "swayshell.ks"
        self.kickstart.write_text("# kickstart de prueba\n", encoding="utf-8")
        self.version_file = self.tree / "VERSION"
        self.version_file.write_text(f"{VERSION}\n", encoding="utf-8")
        self.fix = self.tmp / "fixtures"
        self.fix.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.work_tmp = self.tmp / "tmpdir"
        self.work_tmp.mkdir()
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.log = self.tmp / "calls.log"
        for tool in REAL_TOOLS:
            real = shutil.which(tool)
            if real:
                (self.bin / tool).symlink_to(real)
        for name, body in (("git", GIT), ("gpg", GPG), ("gpgv", GPGV), ("ksvalidator", KSVALIDATOR),
                           ("mkksiso", MKKSISO), ("xorriso", XORRISO), ("mcopy", MCOPY), ("mtype", MTYPE),
                           ("implantisomd5", IMPLANTISOMD5), ("checkisomd5", CHECKISOMD5), ("sfdisk", SFDISK)):
            path = self.bin / name
            path.write_text(f"#!{BASH}\n{body}", encoding="utf-8")
            path.chmod(0o700)
        self.downloads = self.tmp / "downloads"
        self.downloads.mkdir()
        self.iso_name = ISO_NAME.replace("x86_64", self.ARCH)
        self.final_name = FINAL_NAME.replace("x86_64", self.ARCH)
        self.iso = self.downloads / self.iso_name
        self.iso.write_bytes(ISO_BYTES)
        self.checksum = self.downloads / CHECKSUM_NAME.replace("x86_64", self.ARCH)
        self.checksum.write_text(checksum_text(self.iso_name), encoding="utf-8", newline="")
        self.keys = self.tmp / "keys"
        self.keys.mkdir()
        (self.keys / "RPM-GPG-KEY-fedora-43-primary").write_text("clave de prueba\n", encoding="utf-8")
        self.fixture("git_status", "")
        self.fixture("status", validsig())
        for name in ("gpgv_rc", "ks_rc", "mk_rc"):
            self.fixture(name, "0\n")
        (self.fix / "menu").mkdir()
        self.fixture("cfg_ks", CFG_KS)
        self.fixture("cfg_old", CFG_OLD)
        self.fixture("volid", LABEL)

    def fixture(self, name, content):
        path = self.fix / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")

    def set_checksum(self, content):
        self.checksum.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def run_script(self, *args, lang="en", env=None):
        environment = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "TMPDIR": str(self.work_tmp),
            "LANG": lang,
            "LOG": str(self.log),
            "FIX": str(self.fix),
        }
        environment.update(env or {})
        return subprocess.run(  # noqa: S603 - fixed Bash and the script under test, in a temporary tree
            [BASH, str(self.script), *args], capture_output=True, text=True, env=environment, timeout=60, check=False,
            input="",  # the input of the script is a pipe, never /dev/null: only the script can make one
        )

    def build(self, *, iso=None, checksum=None, output=None, keys=None, **kwargs):
        return self.run_script("--iso", str(iso or self.iso), "--checksum", str(checksum or self.checksum),
                               "--output", str(output or self.out), "--keys-dir", str(keys or self.keys), **kwargs)

    def calls(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def called(self, program):
        return [line for line in self.calls() if line.split(" ", 1)[0] == program]

    def work_pattern(self):
        """The private work directory: inside the output directory, never in the default temporary one."""
        return r"(" + re.escape(str(self.out)) + r"/\.swayshell-iso\.[^/ ]+)"

    def assert_failed_closed(self, result, message, *, mkksiso_calls=0):
        """The build fails with `message`, publishes nothing and leaves no temporary files.

        `mkksiso_calls` is how many times mkksiso has run so far in the test (the log is not cleared between
        builds): zero for every case that must stop before building the ISO.
        """
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(list(self.out.iterdir()), [], "ni una ISO publicada ni el directorio de trabajo")
        self.assertEqual(list(self.work_tmp.iterdir()), [], "nada en el directorio temporal por defecto")
        self.assertEqual(len(self.called("mkksiso")), mkksiso_calls)


class BuildScriptSourceTest(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text(encoding="utf-8")
        self.code = "\n".join(line for line in self.text.splitlines() if not line.lstrip().startswith("#"))

    def test_syntax_and_shellcheck(self):
        result = subprocess.run(  # noqa: S603 - fixed Bash syntax check of the repository script
            [BASH, "-n", str(SCRIPT)], capture_output=True, text=True, timeout=60, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        shellcheck = shutil.which("shellcheck")
        if shellcheck is None:
            self.skipTest("shellcheck no está instalado")
        result = subprocess.run(  # noqa: S603 - absolute shellcheck from shutil.which on the repository script
            [shellcheck, str(SCRIPT)], capture_output=True, text=True, timeout=60, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_it_verifies_with_gpgv_and_builds_with_mkksiso_as_a_regular_user(self):
        self.assertTrue(self.text.startswith("#!/usr/bin/env bash\n"))
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertIn("set -euo pipefail", self.code)
        self.assertIn("umask 077", self.code)
        self.assertIn("(( EUID == 0 ))", self.code)
        self.assertRegex(self.code, r"gpgv --status-fd 1 --keyring ")
        # mkefiboot needs root before lorax 46.3 and not from then on: it is always skipped, whatever the version.
        self.assertRegex(self.code, r"(?m)^mkksiso --skip-mkefiboot --no-md5sum --ks ")
        self.assertNotRegex(self.code, r"\b(sudo|eval|source|pkexec|doas)\b|\bsu -")
        self.assertNotRegex(self.code, r"(?m)^\s*\. ")

    def test_the_efi_image_gets_the_menus_and_the_iso_is_written_again_and_checked(self):
        for needle in ("mcopy -o -i \"$work/efiboot.img\"", "-boot_image any replay", "-volid \"$label\"",
                       "-map \"$work/efiboot.img\" /images/efiboot.img",
                       "-append_partition 2 \"$esp_guid\" \"$work/efiboot.img\"",
                       "esp_guid=" + GUID,
                       "mtype -i \"$work/final-efiboot.img\"", "cmp -s -- \"$work/efiboot.img\"",
                       "inst\\.ks=hd:LABEL=", "sfdisk --dump -- \"$1\"", "iflag=fullblock"):
            self.assertIn(needle, self.code)
        need = " ".join(line.strip(" \\") for line in self.code.splitlines()
                        if line.startswith(("need ", "    mcopy mtype")))
        for tool in ("xorriso", "mcopy", "mtype", "head", "cp", "ln", "cmp", "dd", "sfdisk", "implantisomd5",
                     "checkisomd5"):
            self.assertIn(f" {tool}", need)
        self.assertNotIn(" install", need)
        # It is published without overwriting, from the work directory (same filesystem): never mv or cp over it.
        self.assertIn("ln -- \"$work/final.iso\" \"$final\"", self.code)
        self.assertNotRegex(self.code, r"\b(mv|cp)\b[^\n]*\"\$final\"")

    def test_the_kickstart_goes_to_mkksiso_as_a_private_copy_named_ks_cfg_and_its_menus_are_not_grub_conf(self):
        code = self.code
        self.assertIn("ks_name=ks.cfg", code)
        self.assertIn("cp -- \"$kickstart\" \"$work/$ks_name\"", code)
        self.assertIn("ksvalidator -v \"F$fedora\" \"$work/$ks_name\"", code)
        self.assertIn("mkksiso --skip-mkefiboot --no-md5sum --ks \"$work/$ks_name\"", code)
        self.assertNotIn("--ks \"$kickstart\"", code)
        self.assertNotIn("ksvalidator -v \"F$fedora\" \"$kickstart\"", code)
        self.assertNotIn("grub.conf", self.text)  # mkksiso does not edit isolinux/grub.conf
        self.assertIn(r"/ks\.cfg([[:space:]]|$)", code)

    def test_xorriso_gets_the_arguments_in_the_order_each_layout_needs(self):
        code = self.code
        x86 = code[code.index("if [[ $arch == x86_64 ]]; then\n    xorriso"):]
        x86 = x86[:x86.index("else\n")]
        self.assertLess(x86.index("-boot_image any replay"), x86.index("-append_partition 2"))
        self.assertNotIn("-map", x86)
        aarch64 = code[code.index("else\n    xorriso -indev"):]
        aarch64 = aarch64[:aarch64.index("fi\n")]
        self.assertLess(aarch64.index("-map"), aarch64.index("-boot_image any replay"))
        self.assertNotIn("-append_partition", aarch64)
        # x86_64 reads partition 2 and never the tree (the image is not there); aarch64 reads the tree file.
        reader = code[code.index("efi_image_of() {"):]
        reader = reader[:reader.index("\n}\n")]
        self.assertIn("efi_partition \"$@\"", reader)
        self.assertIn("extract_from_iso \"$1\" images/efiboot.img \"$2\"", reader)

    def test_the_md5_sum_goes_in_after_the_last_xorriso_and_is_checked_before_publishing(self):
        code = self.code
        implant = code.index("implantisomd5 --force \"$work/final.iso\"")
        self.assertGreater(implant, code.rindex("xorriso -indev"))
        self.assertLess(implant, code.index("menus_label \"$work/final.iso\""))
        self.assertLess(implant, code.index("mtype -i \"$work/final-efiboot.img\""))
        check = code.index("checkisomd5 \"$work/final.iso\"")
        self.assertGreater(check, code.index("mtype -i \"$work/final-efiboot.img\""))
        self.assertLess(check, code.index("ln -- \"$work/final.iso\" \"$final\""))
        # nothing writes the final ISO after the sum is in, and both programs are required at the start
        self.assertEqual(code.count("-outdev \"$work/final.iso\""), 2)  # the two layouts, both before it
        self.assertLess(code.rindex("-outdev \"$work/final.iso\""), implant)
        self.assertNotIn("--no-md5sum", code[implant:])
        need = code[code.index("\nneed git"):code.index("[[ -f $iso")]
        self.assertIn(" implantisomd5", need)
        self.assertIn(" checkisomd5", need)
        self.assertRegex(code, r"implantisomd5 --force \"\$work/final\.iso\" > /dev/null \|\|\n\s+fail ")
        self.assertRegex(code, r"checkisomd5 \"\$work/final\.iso\" < /dev/null > /dev/null 2>&1 \|\|\n\s+fail ")

    def test_mtools_runs_with_a_fixed_environment_set_before_the_first_use(self):
        code = self.code
        env = code.index("export MTOOLS_SKIP_CHECK=1 MTOOLSRC=/dev/null")
        self.assertLess(env, code.index("mcopy -o -i"))
        self.assertLess(env, code.index("mtype -i"))
        # MTOOLSRC=/dev/null does not leave out ~/.mtoolsrc: both commands run with an empty HOME of the work directory.
        self.assertLess(code.index("mtools_home=$work/mtools-home"), env)
        self.assertIn("HOME=$mtools_home mcopy -o -i", code)
        self.assertIn("HOME=$mtools_home mtype -i", code)

    def test_hard_links_are_tried_in_the_work_directory_before_anything_is_used(self):
        code = self.code
        link = code.index("ln -- \"$work/linktest\" \"$work/linktest.link\"")
        self.assertGreater(link, code.index("work=$(mktemp -d"))
        for later in ("ksvalidator -v", "head -c", "verify_checksum_signature \"$keys_dir\"",
                      "git -C \"$root\" archive", "mkksiso --skip"):
            self.assertLess(link, code.index(later), later)
        self.assertIn("--output", code[link:link + 600])

    def test_the_checksum_and_the_iso_are_private_copies_that_are_read_once(self):
        code = self.code
        self.assertIn("head -c $((checksum_bytes + 1)) < \"$checksum\" > \"$work/CHECKSUM\"", code)
        self.assertIn("stat --format=%s -- \"$work/CHECKSUM\"", code)
        self.assertNotIn("stat --format=%s -- \"$checksum\"", code)
        self.assertLess(code.index("head -c"), code.index("verify_checksum_signature \"$keys_dir\""))
        self.assertIn("cp --reflink=auto -- \"$iso\" \"$work/$iso_name\"", code)
        self.assertIn("digest_of \"$work/$iso_name\"", code)
        self.assertNotIn("digest_of \"$iso\"", code)
        self.assertIn("\"$work/$iso_name\" \"$work/swayshell.iso\"", code)
        self.assertLess(code.index("cp --reflink=auto"), code.index("mkksiso --skip-mkefiboot"))

    def test_it_uses_the_network_never_and_a_private_temporary_directory(self):
        self.assertNotRegex(self.code, r"(?i)\b(curl|wget|ftp|http|https|nc|ssh|scp|rsync)\b")
        # The work directory is in the output directory (not in a RAM disk) and every tool uses it for its files.
        self.assertIn("work=$(mktemp -d -p \"$output\" .swayshell-iso.XXXXXX)", self.code)
        self.assertIn("export TMPDIR=$work", self.code)
        self.assertIn("trap 'rm -rf -- \"$work\"' EXIT", self.code)
        self.assertIn("mkdir -m 0700 -- \"$work/gnupg\"", self.code)
        slash = "/"  # the patterns below are search regexes, not temporary files
        forbidden = "|".join(
            (
                slash + r"tmp\b",
                slash + "var" + slash + r"tmp\b",
                r"\$\$",
                "mktemp -u",
            )
        )
        self.assertNotRegex(self.code, forbidden)

    def test_it_hardcodes_no_iso_url_sum_fingerprint_or_key_file(self):
        self.assertNotRegex(self.text, r"https?://[A-Za-z0-9._/-]*\.iso\b")
        self.assertNotRegex(self.code, r"\b[0-9a-f]{64}\b")
        self.assertNotRegex(self.code, r"\b[0-9A-F]{40}\b")
        self.assertNotIn("base.env", self.text)
        self.assertNotIn("2147483648", self.code)  # no release asset limit: nothing is published
        self.assertIn("[[ ! -e $final && ! -L $final ]]", self.code)

    def test_the_removed_files_stay_removed(self):
        for name in ("config/iso/base.env", "scripts/test-iso-boot.sh", "tests/unit/test_iso_boot.py"):
            self.assertFalse((ROOT / name).exists(), name)


class UsageTest(IsoBuildCase):
    def test_usage_errors_leave_nothing_and_call_nothing(self):
        iso, checksum, out = str(self.iso), str(self.checksum), str(self.out)
        for args in ((), ("--iso", iso), ("--iso", iso, "--checksum", checksum), ("--iso", iso, "--checksum"),
                     ("--iso", iso, "--checksum", checksum, "--output", out, "--unknown", "x"),
                     ("--iso", iso, "--checksum", checksum, "--output", out, "stray"),
                     ("--iso", "", "--checksum", checksum, "--output", out),
                     ("--iso", iso, "--checksum", "", "--output", out),
                     ("--iso", iso, "--checksum", checksum, "--output", "")):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assert_failed_closed(result, "Usage: build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORY")
                self.assertEqual(self.calls(), [])

    def test_messages_follow_lc_all_then_lc_messages_then_lang(self):
        spanish = "Uso: build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORIO"
        english = "Usage: build-iso.sh --iso ISO --checksum CHECKSUM --output DIRECTORY"
        for lang, env, expected in (("es", {}, spanish), ("en", {}, english), ("es_ES.UTF-8", {}, spanish),
                                    ("en_US.UTF-8", {}, english), ("es", {"LC_ALL": "en"}, english),
                                    ("en", {"LC_ALL": "es"}, spanish), ("en", {"LC_MESSAGES": "es"}, spanish),
                                    ("es", {"LC_MESSAGES": "en"}, english),
                                    ("en", {"LC_ALL": "es", "LC_MESSAGES": "en"}, spanish)):
            with self.subTest(lang=lang, env=env):
                result = self.run_script(lang=lang, env=env)
                self.assertEqual(result.returncode, 1)
                self.assertIn(expected, result.stderr)

    def test_the_inputs_must_be_regular_files_and_the_output_a_directory(self):
        message = "The ISO and CHECKSUM must be regular files, and the output a directory."
        link = self.downloads / ISO_NAME.replace("x86_64", "aarch64")
        link.symlink_to(self.iso)
        checksum_link = self.downloads / "link-CHECKSUM"
        checksum_link.symlink_to(self.checksum)
        plain = self.tmp / "plain"
        plain.write_text("x", encoding="utf-8")
        for kwargs in ({"iso": self.downloads / "missing.iso"}, {"iso": self.downloads}, {"iso": link},
                       {"checksum": self.downloads / "missing-CHECKSUM"}, {"checksum": checksum_link},
                       {"checksum": self.downloads}, {"output": plain}, {"output": self.tmp / "nope"}):
            with self.subTest(kwargs=kwargs):
                self.assert_failed_closed(self.build(**kwargs), message)
        self.assertEqual(self.called("gpgv"), [])

    def test_a_missing_tool_stops_the_build_before_anything_is_read(self):
        for tool in ("git", "gpg", "gpgv", "mkksiso", "ksvalidator", "gzip", "sha256sum", "xorriso", "mcopy", "mtype",
                     "head", "cp", "chmod", "ln", "cmp", "dd", "sfdisk", "implantisomd5", "checkisomd5"):
            with self.subTest(tool=tool):
                hidden = self.bin / tool
                kept = hidden.with_name(tool + ".kept")
                hidden.rename(kept)
                try:
                    result = self.build()
                finally:
                    kept.rename(hidden)
                self.assert_failed_closed(result, f"The tool {tool} is missing.")
                self.assertEqual(self.called("gpgv"), [])

    def test_the_iso_must_be_the_original_netinst_of_fedora(self):
        message = "The ISO must be the official Fedora netinst, Server or Everything edition, with its original name."
        for name in ("Fedora-Server-dvd-x86_64-43-1.6.iso", "Fedora-Workstation-Live-x86_64-43-1.6.iso",
                     "Fedora-Server-netinst-x86_64-43-1.6.iso.sh", "my-Fedora-Server-netinst-x86_64-43-1.6.iso",
                     "Fedora-Server-netinst-ppc64le-43-1.6.iso", "Fedora-Server-netinst-x86_64-43.iso",
                     "Fedora-Server-netinst-x86_64-43-1.6.ISO", "fedora.iso", "Fedora-Server-netinst-x86_64-x-1.6.iso"):
            with self.subTest(name=name):
                renamed = self.downloads / name
                renamed.write_bytes(ISO_BYTES)
                self.assert_failed_closed(self.build(iso=renamed), message)

    def test_the_other_edition_and_arch_are_accepted_and_name_the_output(self):
        for name, arch in (("Fedora-Everything-netinst-x86_64-43-1.6.iso", "x86_64"),
                           ("Fedora-Everything-netinst-aarch64-44-1.1.iso", "aarch64"),
                           ("Fedora-Server-netinst-aarch64-43-1.6.1.iso", "aarch64")):
            with self.subTest(name=name):
                iso = self.downloads / name
                iso.write_bytes(ISO_BYTES)
                self.set_checksum(checksum_text(name=name))
                result = self.build(iso=iso)
                self.assertEqual(result.returncode, 0, result.stderr)
                final = self.out / f"swayshell-v{VERSION}-{arch}.iso"
                self.assertEqual(result.stdout, f"{final}\n")
                final.unlink()

    def test_the_version_the_clone_and_the_kickstart_are_checked_before_the_signature(self):
        self.version_file.write_text("1.2\n", encoding="utf-8")
        self.assert_failed_closed(self.build(), "VERSION does not hold an X.Y.Z number.")
        self.version_file.write_text(f"{VERSION}\n", encoding="utf-8")
        self.fixture("git_status", " M scripts/install.sh\n")
        self.assert_failed_closed(self.build(), "The repository has uncommitted changes")
        self.fixture("git_status", "")
        self.kickstart.unlink()
        self.assert_failed_closed(self.build(), "config/iso/swayshell.ks is missing.")
        self.kickstart.write_text("# kickstart de prueba\n", encoding="utf-8")
        self.fixture("ks_rc", "1\n")
        self.assert_failed_closed(self.build(), "The kickstart is not valid.")
        self.assertEqual(self.called("gpgv"), [])
        self.assertEqual(self.called("gpg"), [])

    def test_an_existing_iso_is_never_overwritten(self):
        final = self.out / FINAL_NAME
        final.write_text("mine", encoding="utf-8")
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("already exists; it is not overwritten.", result.stderr)
        self.assertEqual(final.read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.called("mkksiso"), [])
        self.assertEqual([path.name for path in self.out.iterdir()], [FINAL_NAME])
        self.assertEqual(list(self.work_tmp.iterdir()), [])
        final.unlink()
        final.symlink_to(self.tmp / "target")
        self.assertIn("already exists", self.build().stderr)
        self.assertFalse((self.tmp / "target").exists())


class BuildFlowTest(IsoBuildCase):
    def test_a_good_build_verifies_the_signature_and_the_sum_before_mkksiso(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        final = self.out / FINAL_NAME
        self.assertEqual(result.stdout, f"{final}\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(final.read_bytes()[:5], b"final")  # what xorriso wrote, not what mkksiso left
        self.assertEqual(final.stat().st_mode & 0o777, 0o600)
        self.assertEqual([path.name for path in self.out.iterdir()], [FINAL_NAME])
        self.assertEqual(list(self.work_tmp.iterdir()), [], "nada en el directorio temporal por defecto")
        self.assertEqual(self.iso.read_bytes(), ISO_BYTES)
        calls = self.calls()
        order = [next(i for i, line in enumerate(calls) if prefix in line)
                 for prefix in ("ksvalidator ", "gpg --batch --quiet --import", "gpg --batch --export", "gpgv ",
                                " archive ", "mkksiso ", "xorriso -osirrox on -indev", "mcopy ", " -outdev ", "implantisomd5 ",
                                "mtype ", "checkisomd5 ")]
        self.assertEqual(order, sorted(order), calls)
        work = self.work_pattern()
        # The kickstart is validated and given to mkksiso as the private copy ks.cfg, whatever the repository calls it.
        self.assertEqual(len(self.called("ksvalidator")), 1)
        self.assertRegex(self.called("ksvalidator")[0], rf"^ksvalidator -v F43 {work}/ks\.cfg$")
        self.assertEqual((self.fix / "seen_ks_name").read_text(encoding="utf-8"), "ks.cfg")
        self.assertEqual((self.fix / "seen_ks").read_bytes(), self.kickstart.read_bytes())
        self.assertNotEqual(self.kickstart.name, "ks.cfg")
        self.assertEqual(self.called("gpg"), [
            f"gpg --batch --quiet --import -- {self.keys}/RPM-GPG-KEY-fedora-43-primary",
            "gpg --batch --export"])
        # The signature is checked against a keyring of the Fedora keys only, in a private GnuPG home.
        self.assertRegex(self.called("gpgv")[0], rf"^gpgv --status-fd 1 --keyring {work}/fedora\.gpg {work}/CHECKSUM$")
        homes = [line for line in calls if line.startswith("env GNUPGHOME=")]
        self.assertEqual(len(homes), 2)
        for line in homes:
            self.assertRegex(line, rf"^env GNUPGHOME={work}/gnupg$")
        self.assertEqual((self.fix / "seen_checksum").read_text(encoding="utf-8"), checksum_text())
        # The content comes from the committed tree of the clone, and the sum of the archive travels with it.
        self.assertIn(f"git -C {self.tree} archive --format=tar --prefix=swayshell/ HEAD", calls)
        self.assertIn(f"git -C {self.tree} status --porcelain --untracked-files=no", calls)
        # mkksiso gets the private copy of the ISO (the one whose sum was checked), never the file of the user.
        self.assertRegex(self.called("mkksiso")[0],
                         rf"^mkksiso --skip-mkefiboot --no-md5sum --ks {work}/ks\.cfg "
                         rf"--add {work}/{re.escape(ARCHIVE)} --add {work}/SHA256SUMS "
                         rf"{work}/{re.escape(ISO_NAME)} {work}/swayshell\.iso$")
        self.assertEqual((self.fix / "seen_iso_sha").read_text(encoding="utf-8"), ISO_SHA256)
        self.assertEqual([line for line in calls if line.startswith("env TMPDIR=")],
                         [line for line in calls if re.fullmatch(rf"env TMPDIR={work}", line)])
        self.assertTrue(any(line.startswith("env TMPDIR=") for line in calls))
        tarball = (self.fix / "seen_tarball").read_bytes()
        self.assertEqual(gzip.decompress(tarball), TAR_BYTES)
        self.assertEqual((self.fix / "seen_sums").read_text(encoding="utf-8"),
                         f"{hashlib.sha256(tarball).hexdigest()}  {ARCHIVE}\n")

    def test_an_output_without_hard_links_fails_at_the_start_before_anything_is_used(self):
        # A FAT or exFAT output (a USB stick) cannot take the final `ln`: it is found with a test link in the work
        # directory, not after all the work.
        ln = self.bin / "ln"
        ln.unlink()
        ln.write_text(f"#!{BASH}\nprintf 'ln %s\\n' \"$*\" >> \"$LOG\"\nexit 1\n", encoding="utf-8")
        ln.chmod(0o700)
        result = self.build()
        self.assert_failed_closed(result, "does not support hard links (FAT or exFAT?): use another directory with --output.")
        work = self.work_pattern()
        self.assertEqual(len(self.called("ln")), 1)
        self.assertRegex(self.called("ln")[0], rf"^ln -- {work}/linktest {work}/linktest\.link$")
        for program in ("ksvalidator", "gpg", "gpgv", "git", "xorriso"):
            self.assertEqual([line for line in self.called(program) if " archive " in line or program != "git"], [],
                             program)
        self.assertIn("no admite enlaces duros", self.build(lang="es").stderr)

    def test_the_signed_text_may_list_other_files_of_the_same_checksum(self):
        body = (f"# {CHECKSUM_NAME}\nSHA256 (Fedora-Server-dvd-x86_64-43-1.6.iso) = {OTHER_SHA256}\n"
                f"SHA256 ({ISO_NAME}) = {ISO_SHA256}\n")
        self.set_checksum(signed(body))
        self.assertEqual(self.build().returncode, 0)

    def test_a_signature_that_is_not_valid_is_rejected_before_the_iso_is_read(self):
        not_valid = "The CHECKSUM signature is not valid."
        not_fedora = "CHECKSUM is not signed by a Fedora key of the system."
        key = FAKE_FINGERPRINT
        cases = (
            ("rc 1 with BADSIG", f"[GNUPG:] BADSIG {key} x\n", 1, not_valid),
            ("rc 2 with nothing", "", 2, not_valid),
            ("rc 1 with NO_PUBKEY", f"[GNUPG:] NO_PUBKEY {key}\n", 2, not_valid),
            ("rc 0 with nothing", "", 0, not_fedora),
            ("rc 0 with only GOODSIG", f"[GNUPG:] GOODSIG {key} x\n", 0, not_fedora),
            ("rc 0 with BADSIG and VALIDSIG", f"[GNUPG:] BADSIG {key} x\n{validsig()}", 0, not_fedora),
            ("rc 0 with NO_PUBKEY and VALIDSIG", f"[GNUPG:] NO_PUBKEY {key}\n{validsig()}", 0, not_fedora),
            ("rc 0 with ERRSIG and VALIDSIG", f"[GNUPG:] ERRSIG {key} 1 8 00 1 9\n{validsig()}", 0, not_fedora),
            ("rc 0 with EXPSIG and VALIDSIG", f"[GNUPG:] EXPSIG {key} x\n{validsig()}", 0, not_fedora),
            ("rc 0 with EXPKEYSIG and VALIDSIG", f"[GNUPG:] EXPKEYSIG {key} x\n{validsig()}", 0, not_fedora),
            ("rc 0 with REVKEYSIG and VALIDSIG", f"[GNUPG:] REVKEYSIG {key} x\n{validsig()}", 0, not_fedora),
            ("rc 0 with two VALIDSIG", validsig() + validsig("FEDCBA9876543210FEDCBA9876543210FEDCBA98"), 0,
             not_fedora),
            ("rc 0 with VALIDSIG written as text", f"x [GNUPG:] VALIDSIG {key}\n", 0, not_fedora),
        )
        # Even if the signed sum would be wrong too, the signature is what stops the build.
        self.set_checksum(checksum_text(digest=OTHER_SHA256))
        for label, status, code, message in cases:
            with self.subTest(label):
                self.fixture("status", status)
                self.fixture("gpgv_rc", f"{code}\n")
                self.assert_failed_closed(self.build(), message)
        self.assertEqual([line for line in self.called("git") if " archive " in line], [])

    def test_an_unsigned_or_unexpected_checksum_is_rejected(self):
        body = f"SHA256 ({ISO_NAME}) = {ISO_SHA256}\n"
        message = "CHECKSUM is not a single signed message."
        good = checksum_text()
        cases = {
            "plain text": body,
            "empty": "",
            "two messages": good + good,
            "text after the signature": good + body,
            "text before the message": body + good,
            "carriage return": good.replace("\n", "\r\n"),
            "no signature block": good.split("-----BEGIN PGP SIGNATURE-----")[0],
            "no end of signature": good.replace("-----END PGP SIGNATURE-----\n", ""),
            "a message inside the text": signed(body + good),
        }
        for label, content in cases.items():
            with self.subTest(label):
                self.set_checksum(content)
                self.assert_failed_closed(self.build(), message)
        # Blank lines after the signature are not text.
        self.set_checksum(good + "\n\n")
        self.assertEqual(self.build().returncode, 0)

    def test_the_signed_checksum_must_hold_exactly_one_sum_for_the_iso(self):
        message = f"The signed CHECKSUM does not hold a single sum for {ISO_NAME}."
        line = f"SHA256 ({ISO_NAME}) = {ISO_SHA256}\n"
        cases = {
            "no line": "# nothing\n",
            "line of another file": f"SHA256 (Fedora-Server-dvd-x86_64-43-1.6.iso) = {ISO_SHA256}\n",
            "the same line twice": line + line,
            "two different sums": line + f"SHA256 ({ISO_NAME}) = {OTHER_SHA256}\n",
            "upper case digest": f"SHA256 ({ISO_NAME}) = {ISO_SHA256.upper()}\n",
            "short digest": f"SHA256 ({ISO_NAME}) = {ISO_SHA256[:-1]}\n",
            "long digest": f"SHA256 ({ISO_NAME}) = {ISO_SHA256}0\n",
            "another algorithm": f"SHA512 ({ISO_NAME}) = {ISO_SHA256}\n",
            "the name only inside a comment": f"# SHA256 ({ISO_NAME}) = {ISO_SHA256}\n",
            "a longer name": f"SHA256 (x{ISO_NAME}) = {ISO_SHA256}\n",
            "indented": f" SHA256 ({ISO_NAME}) = {ISO_SHA256}\n",
        }
        for label, body in cases.items():
            with self.subTest(label):
                self.set_checksum(signed(body))
                self.assert_failed_closed(self.build(), message)

    def test_an_iso_with_another_sum_than_the_signed_one_is_not_used(self):
        message = "The ISO does not have the SHA-256 of the signed CHECKSUM: it is not used."
        self.set_checksum(checksum_text(digest=OTHER_SHA256))
        self.assert_failed_closed(self.build(), message)
        self.set_checksum(checksum_text())
        for content in (ISO_BYTES + b"x", ISO_BYTES[:-1], b"", b"\x00" * len(ISO_BYTES)):
            with self.subTest(size=len(content)):
                self.iso.write_bytes(content)
                self.assert_failed_closed(self.build(), message)
        self.assertEqual([line for line in self.called("git") if " archive " in line], [])

    def test_the_checksum_must_not_be_huge(self):
        self.set_checksum(checksum_text() + "# " + "x" * 1048576 + "\n")
        self.assert_failed_closed(self.build(), "CHECKSUM is too large to be the Fedora file.")
        self.assertEqual(self.called("gpgv"), [])

    def test_the_keys_come_only_from_regular_primary_fedora_key_files(self):
        message = "There are no Fedora keys in"
        for key in list(self.keys.iterdir()):
            key.unlink()
        self.assert_failed_closed(self.build(), message)
        (self.keys / "RPM-GPG-KEY-fedora-43-secondary").write_text("x", encoding="utf-8")
        (self.keys / "RPM-GPG-KEY-other-primary").write_text("x", encoding="utf-8")
        (self.keys / "RPM-GPG-KEY-fedora-44-primary").mkdir()
        outside = self.tmp / "outside-key"
        outside.write_text("x", encoding="utf-8")
        (self.keys / "RPM-GPG-KEY-fedora-45-primary").symlink_to(outside)
        self.assert_failed_closed(self.build(), message)
        self.assertEqual(self.called("gpg"), [])
        self.assert_failed_closed(self.build(keys=self.tmp / "no-such-directory"), message)

    def test_a_keyring_that_cannot_be_prepared_stops_the_build(self):
        message = "Could not prepare the keyring with the Fedora keys."
        self.fixture("import_rc", "2\n")
        self.assert_failed_closed(self.build(), message)
        (self.fix / "import_rc").unlink()
        self.fixture("export_empty", "")
        self.assert_failed_closed(self.build(), message)
        self.assertEqual(self.called("gpgv"), [])

    def test_a_failed_git_archive_stops_the_build(self):
        self.fixture("archive_rc", "1\n")
        self.assert_failed_closed(self.build(), "Could not create the tarball from the repository.")

    def test_mkksiso_failure_or_an_empty_iso_publishes_nothing(self):
        self.fixture("mk_rc", "1\n")
        self.assert_failed_closed(self.build(), "mkksiso could not build the ISO.", mkksiso_calls=1)
        self.fixture("mk_rc", "0\n")
        self.fixture("mk_size", "0\n")
        self.assert_failed_closed(self.build(), "mkksiso left an empty ISO.", mkksiso_calls=2)

    def test_the_failure_messages_are_also_in_spanish(self):
        self.fixture("gpgv_rc", "1\n")
        self.assertIn("La firma de CHECKSUM no es válida.", self.build(lang="es").stderr)
        self.fixture("gpgv_rc", "0\n")
        self.set_checksum(checksum_text(digest=OTHER_SHA256))
        self.assertIn("La ISO no tiene el SHA-256 del CHECKSUM firmado: no se usa.", self.build(lang="es").stderr)
        self.fixture("status", "")
        self.assertIn("CHECKSUM no está firmado por una clave de Fedora del sistema.", self.build(lang="es").stderr)


def menu_key(menu):
    return menu.replace("/", "_")


class EfiImageAndMenusTest(IsoBuildCase):
    """With --skip-mkefiboot mkksiso leaves the EFI image alone: the script edits it, writes the ISO and checks it."""

    def rebuilds(self):
        return [line for line in self.called("xorriso") if " -outdev " in line]

    def set_menu(self, menu, text):
        self.fixture(f"menu/{menu_key(menu)}", text)

    def test_x86_64_the_efi_image_is_partition_2_and_the_final_iso_carries_the_edited_one_there(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        work = self.work_pattern()
        for menu in UEFI_MENUS:
            self.assertRegex("\n".join(self.called("mcopy")),
                             rf"(?m)^mcopy -o -i {work}/efiboot\.img {work}/menus/{re.escape(menu)} ::{re.escape(menu)}$")
        self.assertEqual(len(self.called("mcopy")), len(UEFI_MENUS))
        # replay first, then the appended partition; no -map: the image is not a file of the tree.
        self.assertEqual(len(self.rebuilds()), 1)
        self.assertRegex(self.rebuilds()[0],
                         rf"^xorriso -indev {work}/swayshell\.iso -outdev {work}/final\.iso -boot_image any replay "
                         rf"-volid {LABEL} -append_partition 2 {GUID} {work}/efiboot\.img$")
        self.assertNotIn(" -map ", self.rebuilds()[0])
        # The image is read from partition 2 of the ISO of mkksiso and of the final ISO, never from the tree.
        self.assertEqual(len(self.called("sfdisk")), 2)
        self.assertEqual([line for line in self.called("xorriso") if "images/efiboot.img" in line], [])
        # What the final ISO holds in partition 2: the old records of mkksiso and the two edited menus.
        final = (self.out / FINAL_NAME).read_bytes()
        self.assertEqual(len(final), PARTITION_AT + IMAGE_BYTES)
        records = "".join(f"@@ {menu}\n{text}@@END\n" for text in (CFG_OLD, CFG_KS) for menu in UEFI_MENUS)
        self.assertEqual(final[PARTITION_AT:].rstrip(b"\0").decode(), records)
        self.assertEqual(len(self.called("mtype")), len(UEFI_MENUS))

    def test_x86_64_an_iso_without_the_efi_partition_stops_the_build(self):
        self.fixture("no_efiboot", "")
        self.assert_failed_closed(self.build(), "The ISO has no EFI partition 2 (the UEFI boot image of x86_64).",
                                  mkksiso_calls=1)
        self.assertEqual(self.called("mcopy"), [])
        self.assertEqual(self.rebuilds(), [])

    def test_x86_64_a_partition_table_that_cannot_be_read_or_is_not_an_efi_one_stops_the_build(self):
        cases = (
            ("sfdisk_fail", "", "Could not read the partition table of"),
            ("part_type", "0FC63DAF-8483-4772-8E79-3D69D8477DE4\n", "is not an EFI system partition."),
            ("part_type", "83\n", "is not an EFI system partition."),
            ("part_sector", "4096\n", "has a partition 2 that is not recognised"),
            ("part_size", "0\n", "has a partition 2 that is not recognised"),
            ("part_size", "524289\n", "has a partition 2 that is not recognised"),
            ("part_size", "16\n", "is truncated: the EFI partition 2 does not fit in the file."),
            ("part_start", "99999\n", "is truncated: the EFI partition 2 does not fit in the file."),
        )
        for count, (name, content, message) in enumerate(cases, start=1):
            with self.subTest(name=name, content=content):
                self.fixture(name, content)
                self.assert_failed_closed(self.build(), message, mkksiso_calls=count)
                (self.fix / name).unlink()
        self.assertEqual(self.called("mcopy"), [])
        self.assertEqual(self.rebuilds(), [])

    def test_x86_64_the_partition_type_may_be_the_gpt_guid_in_lower_case_or_the_dos_code(self):
        for ptype in (GUID.lower(), "ef", "EF"):
            with self.subTest(ptype=ptype):
                self.fixture("part_type", ptype + "\n")
                result = self.build()
                self.assertEqual(result.returncode, 0, result.stderr)
                (self.out / FINAL_NAME).unlink()

    def test_x86_64_a_final_iso_without_the_partition_or_with_the_old_one_is_caught(self):
        self.fixture("xorriso_skip_map", "")
        self.assert_failed_closed(self.build(), "The final ISO has no EFI partition 2 (the UEFI boot image of x86_64).",
                                  mkksiso_calls=1)
        (self.fix / "xorriso_skip_map").unlink()
        self.fixture("xorriso_old_part", "")
        self.assert_failed_closed(self.build(), "The final ISO does not carry the edited EFI image.", mkksiso_calls=2)

    def test_mkksiso_without_skip_mkefiboot_would_fail_like_an_old_lorax_for_a_user_without_root(self):
        path = self.bin / "mkksiso"
        path.write_text(path.read_text(encoding="utf-8").replace("--skip-mkefiboot", "--other"), encoding="utf-8")
        self.assert_failed_closed(self.build(), "mkksiso could not build the ISO.", mkksiso_calls=1)

    def test_every_menu_of_the_iso_must_send_the_installer_to_the_kickstart(self):
        for count, menu in enumerate(UEFI_MENUS + BIOS_MENUS, start=1):
            with self.subTest(menu=menu):
                self.set_menu(menu, CFG_OLD)
                result = self.build()
                self.assert_failed_closed(result, f"The boot menu {menu} of the ISO has no inst.ks=hd:LABEL",
                                          mkksiso_calls=count)
                self.assertEqual(self.rebuilds(), [])
                (self.fix / "menu" / menu_key(menu)).unlink()

    def test_the_menus_must_name_the_same_label(self):
        self.set_menu("isolinux/isolinux.cfg", CFG_KS.replace(f"inst.ks=hd:LABEL={LABEL}", "inst.ks=hd:LABEL=Other-1"))
        self.assert_failed_closed(self.build(), "The boot menus of the ISO point to different labels",
                                  mkksiso_calls=1)
        self.assertEqual(self.rebuilds(), [])

    def test_a_label_or_kickstart_name_that_is_not_the_one_of_mkksiso_does_not_count(self):
        for text in (CFG_OLD + "# inst.ks=hd:LABEL=x:/other.cfg\n", CFG_OLD + "inst.ks=cdrom:/ks.cfg\n",
                     CFG_OLD + f"xinst.ks=hd:LABEL={LABEL}:/ks.cfg2\n",
                     # the name of the file of the repository: mkksiso would write this if it got that file
                     CFG_OLD + f"inst.ks=hd:LABEL={LABEL}:/swayshell.ks\n"):
            with self.subTest(text=text):
                self.set_menu("EFI/BOOT/grub.cfg", text)
                self.assertEqual(self.build().returncode, 1)
        self.assertEqual(self.rebuilds(), [])

    def test_the_uefi_menu_must_exist_and_on_x86_64_a_bios_menu_too(self):
        self.set_menu("EFI/BOOT/grub.cfg", "DROP")
        self.assert_failed_closed(self.build(), "The ISO has no UEFI boot menu EFI/BOOT/grub.cfg.", mkksiso_calls=1)
        (self.fix / "menu" / menu_key("EFI/BOOT/grub.cfg")).unlink()
        for menu in BIOS_MENUS:
            self.set_menu(menu, "DROP")
        self.assert_failed_closed(self.build(), "The ISO has no BIOS boot menu", mkksiso_calls=2)

    def test_one_bios_menu_is_enough_and_aarch64_needs_none(self):
        self.set_menu("isolinux/isolinux.cfg", "DROP")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.out / FINAL_NAME).unlink()
        for menu in BIOS_MENUS:
            self.set_menu(menu, "DROP")
        name = "Fedora-Server-netinst-aarch64-43-1.6.iso"
        iso = self.downloads / name
        iso.write_bytes(ISO_BYTES)
        self.set_checksum(checksum_text(name=name))
        result = self.build(iso=iso)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_failed_copy_into_the_efi_image_stops_the_build(self):
        self.fixture("mcopy_fail", "")
        self.assert_failed_closed(self.build(), "Could not copy EFI/BOOT/grub.cfg into the EFI image.",
                                  mkksiso_calls=1)
        self.assertEqual(self.rebuilds(), [])

    def test_a_copy_that_changes_nothing_in_the_efi_image_is_caught_in_the_final_iso(self):
        self.fixture("mcopy_noop", "")
        self.assert_failed_closed(
            self.build(), "The EFI image of the final ISO does not carry the EFI/BOOT/grub.cfg menu with inst.ks.",
            mkksiso_calls=1)

    def test_a_final_iso_whose_menu_lost_the_kickstart_is_caught(self):
        self.fixture("xorriso_old_menu", "")
        self.assert_failed_closed(self.build(), "The boot menu EFI/BOOT/grub.cfg of the ISO has no inst.ks=hd:LABEL",
                                  mkksiso_calls=1)

    def test_a_failed_or_incomplete_xorriso_write_publishes_nothing(self):
        self.fixture("xorriso_fail", "")
        self.assert_failed_closed(self.build(), "xorriso could not write the ISO with the EFI image.", mkksiso_calls=1)
        (self.fix / "xorriso_fail").unlink()
        self.fixture("volid", "another-label")  # the fake refuses a write whose label is not the one of the menus
        self.assert_failed_closed(self.build(), "xorriso could not write the ISO with the EFI image.", mkksiso_calls=2)

    def test_the_iso_that_is_summed_is_the_copy_mkksiso_reads_even_if_the_original_changes(self):
        result = self.build(env={"SWAP_ORIGINAL": str(self.iso)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.iso.read_bytes(), b"swapped")  # the original changed while mkksiso ran
        self.assertEqual((self.fix / "seen_iso_sha").read_text(encoding="utf-8"), ISO_SHA256)
        self.assertNotIn(str(self.iso), self.called("mkksiso")[0])

    def test_a_result_that_appears_while_the_iso_is_built_is_not_overwritten(self):
        final = self.out / FINAL_NAME
        result = self.build(env={"RACE": str(final)})
        self.assertEqual(result.returncode, 1)
        self.assertIn("it is not overwritten.", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(final.read_text(encoding="utf-8"), "mine")
        self.assertEqual([path.name for path in self.out.iterdir()], [FINAL_NAME], "ni rastro del trabajo")


class Aarch64EfiImageTest(IsoBuildCase):
    """On aarch64 the EFI image is the file images/efiboot.img of the ISO9660 tree, with no appended partition."""

    ARCH = "aarch64"

    def rebuilds(self):
        return [line for line in self.called("xorriso") if " -outdev " in line]

    def test_the_efi_image_is_a_file_of_the_tree_mapped_before_the_replay_and_there_is_no_partition(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        work = self.work_pattern()
        self.assertEqual(len(self.rebuilds()), 1)
        self.assertRegex(self.rebuilds()[0],
                         rf"^xorriso -indev {work}/swayshell\.iso -outdev {work}/final\.iso "
                         rf"-map {work}/efiboot\.img /images/efiboot\.img -boot_image any replay -volid {LABEL}$")
        self.assertNotIn("-append_partition", "\n".join(self.called("xorriso")))
        self.assertEqual(self.called("sfdisk"), [])
        self.assertEqual(len(self.called("mcopy")), len(UEFI_MENUS))
        self.assertEqual(len(self.called("mtype")), len(UEFI_MENUS))
        # The tree of the final ISO holds the edited image: the old records of mkksiso and the two edited menus.
        image = (self.fix / "tree.final.iso" / "images" / "efiboot.img").read_bytes()
        records = "".join(f"@@ {menu}\n{text}@@END\n" for text in (CFG_OLD, CFG_KS) for menu in UEFI_MENUS)
        self.assertEqual(image.rstrip(b"\0").decode(), records)
        self.assertEqual([path.name for path in self.out.iterdir()], [self.final_name])

    def test_an_iso_without_the_efi_image_in_its_tree_stops_the_build(self):
        self.fixture("no_efiboot", "")
        self.assert_failed_closed(self.build(), "The ISO has no images/efiboot.img.", mkksiso_calls=1)
        self.assertEqual(self.called("mcopy"), [])
        self.assertEqual(self.rebuilds(), [])

    def test_a_final_iso_without_the_edited_image_is_caught(self):
        self.fixture("xorriso_skip_map", "")
        self.assert_failed_closed(self.build(), "The final ISO does not carry the edited EFI image.", mkksiso_calls=1)

    def test_a_failed_copy_or_a_final_iso_whose_menu_lost_the_kickstart_publishes_nothing(self):
        self.fixture("mcopy_fail", "")
        self.assert_failed_closed(self.build(), "Could not copy EFI/BOOT/grub.cfg into the EFI image.",
                                  mkksiso_calls=1)
        (self.fix / "mcopy_fail").unlink()
        self.fixture("xorriso_old_menu", "")
        self.assert_failed_closed(self.build(), "The boot menu EFI/BOOT/grub.cfg of the ISO has no inst.ks=hd:LABEL",
                                  mkksiso_calls=2)

    def test_a_copy_that_changes_nothing_is_caught_in_the_final_iso(self):
        self.fixture("mcopy_noop", "")
        self.assert_failed_closed(
            self.build(), "The EFI image of the final ISO does not carry the EFI/BOOT/grub.cfg menu with inst.ks.",
            mkksiso_calls=1)

    def test_no_bios_menu_is_needed(self):
        for menu in BIOS_MENUS:
            self.fixture(f"menu/{menu_key(menu)}", "DROP")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)


class MediaCheckAndMtoolsTests:
    """The MD5 sum of the media check (the default boot entry) and the environment of mtools; both architectures."""

    def last_write(self, calls):
        return max(i for i, line in enumerate(calls) if line.startswith("xorriso ") and " -outdev " in line)

    def test_the_sum_is_implanted_in_the_final_iso_after_the_last_xorriso_and_before_every_check(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        work = self.work_pattern()
        self.assertEqual(len(self.called("implantisomd5")), 1)
        self.assertEqual(len(self.called("checkisomd5")), 1)
        self.assertRegex(self.called("implantisomd5")[0], rf"^implantisomd5 --force {work}/final\.iso$")
        self.assertRegex(self.called("checkisomd5")[0], rf"^checkisomd5 {work}/final\.iso$")
        write = self.last_write(calls)
        implant = next(i for i, line in enumerate(calls) if line.startswith("implantisomd5 "))
        check = next(i for i, line in enumerate(calls) if line.startswith("checkisomd5 "))
        self.assertLess(write, implant)
        # Everything that reads the final ISO to check it comes after the sum, and the sum is checked last.
        for i, line in enumerate(calls):
            if i > write and not line.startswith(("implantisomd5 ", "checkisomd5 ")):
                self.assertGreater(i, implant, line)
                self.assertLess(i, check, line)
        self.assertEqual(check, len(calls) - 1, calls)
        # The file that was summed is the one that is published (a hard link of it): the sum is right for it.
        final = self.out / self.final_name
        self.assertEqual((self.fix / "md5.final.iso").read_text(encoding="utf-8"),
                         hashlib.sha256(final.read_bytes()).hexdigest())
        # mkksiso is told not to implant one in its own ISO (the second xorriso would not keep it).
        self.assertIn(" --no-md5sum ", self.called("mkksiso")[0])
        self.assertFalse((self.fix / "md5.swayshell.iso").exists())

    def test_a_failed_implantisomd5_publishes_nothing(self):
        self.fixture("implant_fail", "")
        self.assert_failed_closed(self.build(), "implantisomd5 could not implant the MD5 sum in the final ISO.",
                                  mkksiso_calls=1)
        self.assertEqual(len(self.called("implantisomd5")), 1)
        self.assertEqual(self.called("checkisomd5"), [])
        self.assertIn("no pudo implantar la suma MD5", self.build(lang="es").stderr)

    def test_a_final_iso_whose_sum_is_not_confirmed_publishes_nothing(self):
        # implantisomd5 that exits 0 without leaving a sum (or a sum that is not right): checkisomd5 exits 1.
        self.fixture("implant_noop", "")
        self.assert_failed_closed(self.build(), "checkisomd5 does not confirm the MD5 sum of the final ISO (it runs "
                                  "without terminal input: the sum is missing, wrong, or the check did not finish).",
                                  mkksiso_calls=1)
        self.assertEqual(len(self.called("checkisomd5")), 1)
        self.assertIn("checkisomd5 no confirma la suma MD5 de la ISO final (se ejecuta sin terminal: la suma falta, "
                      "no coincide o la comprobación no terminó).", self.build(lang="es").stderr)

    def test_checkisomd5_gets_dev_null_as_its_input_and_not_the_terminal(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.fix / "checkisomd5_stdin").read_text(encoding="utf-8").splitlines(), ["/dev/null"])

    def test_a_sum_that_is_not_the_one_of_the_file_is_not_confirmed(self):
        # A stale sum (the one of the file before it was written again): checkisomd5 exits 1, as the real one.
        self.fixture("implant_stale", "")
        self.assert_failed_closed(self.build(), "checkisomd5 does not confirm the MD5 sum of the final ISO (it runs ",
                                  mkksiso_calls=1)

    def test_mtools_gets_a_fixed_environment_whatever_the_user_has(self):
        (self.home / ".mtoolsrc").write_text('drive a: file="/nonexistent"\n', encoding="utf-8")
        result = self.build(env={"MTOOLS_SKIP_CHECK": "0", "MTOOLSRC": str(self.home / ".mtoolsrc")})
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = (self.fix / "mtools_env").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(seen), 2 * len(UEFI_MENUS))
        homes = set()
        for line in seen:
            match = re.fullmatch(r"(mcopy|mtype) 1 /dev/null (\S+)", line)
            self.assertIsNotNone(match, line)
            homes.add(match.group(2))
        self.assertEqual(sorted(line.split()[0] for line in seen),
                         sorted(["mcopy"] * len(UEFI_MENUS) + ["mtype"] * len(UEFI_MENUS)))
        # The user's ~/.mtoolsrc is not read: mtools gets an empty directory inside the work directory.
        self.assertEqual(len(homes), 1, homes)
        (mtools_home,) = homes
        self.assertNotEqual(mtools_home, str(self.home))
        self.assertRegex(mtools_home, rf"^{re.escape(str(self.out))}/\.swayshell-iso\.[^/]+/mtools-home$")
        self.assertTrue((self.home / ".mtoolsrc").is_file())


class MediaCheckAndMtoolsX86Test(MediaCheckAndMtoolsTests, IsoBuildCase):
    pass


class MediaCheckAndMtoolsAarch64Test(MediaCheckAndMtoolsTests, IsoBuildCase):
    ARCH = "aarch64"


GUIDE =ROOT / "docs" / "INSTALACION.md"
# Otros sistemas: la guía de la ISO no se compara con ninguno (AGENTS.md, regla 9).
OTHER_SYSTEMS = re.compile(
    r"\b(ubuntu|debian|arch|manjaro|opensuse|suse|mint|gentoo|nixos|windows|macos|gnome|kde|plasma|hyprland|i3)\b",
    re.IGNORECASE,
)
COMPARISON = re.compile(
    r"\b(como en|igual que en|a diferencia de|al estilo de|tipo|similar a|frente a)\b", re.IGNORECASE)
ENDORSEMENT = re.compile(r"\blogo|\brespald|\bpatrocin|\bcertificad", re.IGNORECASE)


def flat(text):
    return " ".join(text.split())


def iso_section():
    text = GUIDE.read_text(encoding="utf-8")
    match = re.search(r"^## Instalar desde la ISO\n(.*?)(?=^## )", text, re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError("falta la sección «Instalar desde la ISO»")
    return match.group(1)


class DocsTest(unittest.TestCase):
    def test_the_iso_section_exists_after_the_verified_install_and_before_the_rollback(self):
        text = GUIDE.read_text(encoding="utf-8")
        self.assertEqual(text.count("\n## Instalar desde la ISO\n"), 1)
        self.assertLess(text.index("## Instalación rápida"), text.index("## Instalar desde la ISO"))
        self.assertLess(text.index("## Instalación verificada (firmas)"), text.index("## Instalar desde la ISO"))
        self.assertLess(text.index("## Instalar desde la ISO"), text.index("## Volver a un release anterior"))

    def test_the_iso_section_says_how_it_is_made_checked_and_installed(self):
        section = flat(iso_section())
        for needle in (
            "swayshell no publica ninguna ISO ni descarga la de Fedora por ti",
            "la creas tú en tu propio equipo con `scripts/build-iso.sh`",
            "ISO oficial de instalación de Fedora que descargas tú",
            "solo para tu uso: no la redistribuyas",
            "`git`", "`fedora-gpg-keys`", "`lorax`", "`pykickstart`",
            "se niega a ejecutarse como root",
            "web oficial de Fedora",
            "fedoraproject.org",
            "`CHECKSUM`",
            "--iso", "--checksum", "--output",
            "El script no usa la red",
            "único mensaje firmado con una clave de Fedora del sistema",
            "SHA-256",
            "no deja nada",
            "no sobrescribe una ISO que ya exista",
            "Anaconda",
            "SELinux y el cortafuegos activos",
            "/usr/share/swayshell",
            "tty1",
            "--from-file",
            "`SHA256SUMS` solo detecta corrupción",
            "aún no se ha probado en una instalación completa real",
            "instalación directa",
            "`xorriso`", "`mtools`", "--skip-mkefiboot", "`images/efiboot.img`", "`inst.ks=hd:LABEL`",
            "git clone --depth 1 --branch vX.Y.Z",
            "el tarball del repositorio",
            "la misma versión de Fedora que la ISO o una más nueva",
            "actualiza antes `fedora-gpg-keys`, `pykickstart` y `lorax`",
            "unas cuatro veces el tamaño de la ISO de Fedora libres",
            "modo BIOS y en modo UEFI (QEMU con OVMF)",
            "tampoco una que aparezca mientras se crea",
            "`sfdisk`", "`dd`", "enlaces duros (no FAT ni exFAT",
            (
                "El script no descarga nada. Al empezar comprueba que ese directorio admite enlaces duros: "
                "primero lee `VERSION` y mira el estado de git, luego crea su carpeta de trabajo"
            ),
            "`mkefiboot` necesita root antes de `lorax` 46.3",
            "corre siempre con `--skip-mkefiboot`",
            "`isomd5sum`", "`implantisomd5`", "`checkisomd5`", "`--no-md5sum`", "`implantisomd5 --force`",
            "después del último `xorriso` y antes de comprobar nada", "`HOME` apunta a un directorio vacío de la carpeta de trabajo",
            "no lee el `~/.mtoolsrc` del usuario", "El espacio libre no se comprueba",
            "una copia privada llamada `ks.cfg`", "el nombre del archivo que recibe",
            "en x86_64 es la partición EFI añadida (la 2), que no es un archivo del árbol de la ISO",
            "`-boot_image any replay` y, después, `-append_partition`",
            "en aarch64 es el archivo `images/efiboot.img` del árbol y se escribe con `-map` antes de ese `replay`",
            "vuelve a leer la ISO final en el mismo sitio",
        ):
            self.assertIn(needle, section)
        self.assertNotIn("antes de leer nada", section)
        self.assertNotIn("antes de descargar o extraer nada", section)
        self.assertNotIn("corre sin root", section)
        self.assertNotIn("tarball del release", section)
        for removed in ("base.env", "ISO_FULL_INSTALL_TESTED", "--ignore-missing", "menos de 2 GiB", "--builder-image",
                        "curl"):
            self.assertNotIn(removed, section)

    def test_the_iso_section_names_no_other_system_makes_no_comparison_and_claims_no_endorsement(self):
        section = iso_section()
        self.assertIsNone(OTHER_SYSTEMS.search(section), OTHER_SYSTEMS.search(section))
        self.assertIsNone(COMPARISON.search(section), COMPARISON.search(section))
        self.assertIsNone(ENDORSEMENT.search(section), ENDORSEMENT.search(section))
        self.assertNotIn("omarchy", section.lower())
        self.assertNotRegex(section, r"!\[")  # no image, so no logo

    def test_the_direct_install_stays_and_the_commands_check_only_the_tarball(self):
        text = GUIDE.read_text(encoding="utf-8")
        for needle in ("## Instalación rápida", "## Instalación verificada (firmas)", "### Instalar desde archivos locales"):
            self.assertIn(needle, text)
        self.assertIn('bash swayshell/scripts/bootstrap.sh --release "$release"', text)
        self.assertNotIn("--ignore-missing", text)
        self.assertEqual(len(re.findall(r"sha256sum --check SHA256SUMS", text)), 2)

    def test_the_release_description_matches_the_workflow(self):
        text = GUIDE.read_text(encoding="utf-8")
        section = flat(text[text.index("## Checksums y firmas de releases"):])
        for needle in ("publica el tarball y `SHA256SUMS` como assets del mismo release",
                       "No publica ninguna ISO", "(#instalar-desde-la-iso)", "solo el trabajo de publicación tiene escritura"):
            self.assertIn(needle, section)
        ci = flat((ROOT / "docs" / "CI.md").read_text(encoding="utf-8"))
        for needle in ("scripts/build-iso.sh", "cada usuario crea la suya en su equipo", "Solo el último paso recibe el token"):
            self.assertIn(needle, ci)
        for removed in ("base.env", "ISO_FULL_INSTALL_TESTED", "test-iso-boot", "QEMU"):
            self.assertNotIn(removed, ci)

    def test_the_readme_and_the_changelog_say_the_user_builds_the_iso_for_own_use(self):
        readme = flat((ROOT / "README.md").read_text(encoding="utf-8"))
        for needle in ("swayshell no publica ninguna", "la creas tú en tu equipo", "con la oficial de Fedora",
                       "para tu uso propio (no la redistribuyas)", "](docs/INSTALACION.md#instalar-desde-la-iso)"):
            self.assertIn(needle, readme)
        paragraph = readme[readme.index("Si prefieres una ISO"):readme.index("## Primeros pasos")]
        self.assertIsNone(ENDORSEMENT.search(paragraph), ENDORSEMENT.search(paragraph))
        history = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        start = history.index("\n## ") + 1
        end = history.find("\n## ", start + 1)
        changelog = flat(history[start:end if end != -1 else len(history)])
        for needle in ("ISO de swayshell creada por cada usuario en su equipo", "GitHub no publica ni sube ninguna ISO",
                       "no se redistribuye"):
            self.assertIn(needle, changelog)

    def test_agents_md_allows_the_user_built_iso_and_nothing_more(self):
        agents = flat((ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("(f) La ISO oficial de instalación de Fedora puede usarse como base de una ISO de swayshell creada "
                      "por el usuario en su propio equipo, a partir de un archivo que el usuario descarga, tras comprobar "
                      "la firma de Fedora y su suma SHA-256; el proyecto ni la descarga ni publica ninguna ISO.", agents)
        self.assertNotIn("iso_url_pattern", agents)
        self.assertNotIn("base.env", agents)

    def test_the_guide_says_how_to_remove_what_the_iso_leaves_and_that_uninstall_takes_the_mark_back(self):
        text = GUIDE.read_text(encoding="utf-8")
        uninstall = text[text.index("\n## Desinstalar\n"):]
        flat_text = uninstall.replace("\n", " ")
        self.assertIn("instalacion-completa", uninstall)
        self.assertIn("la borra", flat_text)
        self.assertIn("sudo rm -- /etc/profile.d/swayshell-primer-inicio.sh", uninstall)
        self.assertIn("sudo rm -r -- /usr/share/swayshell", uninstall)


if __name__ == "__main__":
    unittest.main()
