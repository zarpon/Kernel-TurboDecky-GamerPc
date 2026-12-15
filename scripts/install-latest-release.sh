#!/bin/sh
# Install the newest published TurboDecky kernel (including RCs) and its companion packages.
set -eu

umask 022

REPOSITORY="${TURBODECKY_REPOSITORY:-${KERNELNOTE_REPOSITORY:-zarpon/Kernel-TurboDecky-GamerPc}}"
RELEASE_API="${TURBODECKY_RELEASE_API:-${KERNELNOTE_RELEASE_API:-}}"
RELEASES_API="https://api.github.com/repos/${REPOSITORY}/releases"
TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"
OFFICIAL_REPOSITORY="zarpon/Kernel-TurboDecky-GamerPc"
LIST_HTTP_ERROR=""
ZIP_SHA256=""

die() {
  echo "turbodecky: $*" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "comando obrigatório não encontrado: $1"
}

curl_common() {
  if [ -n "$TOKEN" ]; then
    curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 \
      -H "Authorization: Bearer $TOKEN" "$@"
  else
    curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 "$@"
  fi
}

# Public package and release metadata never need the REST API credential.
curl_public() {
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --retry 2 --connect-timeout 15 --max-time 600 "$@"
}

api_release_manifest() {
  output="$1"
  page=1
  while :; do
    json="$TMP_DIR/releases-$page.json"
    url="${RELEASE_API:-$RELEASES_API?per_page=100&page=$page}"
    if ! http_status="$(curl_common \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      "$url" -o "$json" -w '%{http_code}')"; then
      LIST_HTTP_ERROR="$http_status"
      return 1
    fi
    [ -z "$RELEASE_API" ] || break
    count="$(python3 -c 'import json,sys; data=json.load(open(sys.argv[1])); isinstance(data, list) or sys.exit("lista de releases inválida"); print(len(data))' "$json")" || return 1
    [ "$count" -ge 100 ] || break
    page=$((page + 1))
  done

  python3 - "$TMP_DIR" "$page" "$REPOSITORY" >"$output" <<'PY'
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

directory, pages, repository = sys.argv[1:]
pattern = re.compile(
    r"(?P<version>(?P<major>[0-9]+)\.(?P<minor>[0-9]+)"
    r"(?:\.(?P<patch>[0-9]+)|-rc(?P<rc>[1-9][0-9]*))?)"
    r"\.turbodecky-[A-Za-z0-9.-]+"
)
candidates = []
for index in range(1, int(pages) + 1):
    data = json.loads((Path(directory) / f"releases-{index}.json").read_text())
    for release in ([data] if isinstance(data, dict) else data):
        if release.get("draft") or not release.get("published_at"):
            continue
        tag = release.get("tag_name", "")
        version = pattern.fullmatch(tag)
        if not version:
            continue
        name = f"turbodecky-linux-{version['version']}.turbodecky.zip"
        for item in release.get("assets", []):
            if item.get("name") != name or item.get("state") != "uploaded" or not item.get("size"):
                continue
            url = item.get("browser_download_url", "")
            parts = urlsplit(url)
            if (parts.scheme != "https" or parts.netloc != "github.com"
                or unquote(parts.path) != f"/{repository}/releases/download/{tag}/{name}"
                or parts.query or parts.fragment or any(c.isspace() for c in url)):
                continue
            run_attempt = re.search(r"-run([0-9]+)-attempt([0-9]+)$", tag)
            rank = (int(version["major"]), int(version["minor"]), version["rc"] is None,
                    int(version["patch"] or version["rc"] or 0),
                    int(run_attempt[1]) if run_attempt else 0,
                    int(run_attempt[2]) if run_attempt else 0, release["published_at"])
            candidates.append((rank, tag, name, url))

if not candidates:
    raise SystemExit("nenhuma release pública do kernel com ZIP completo foi encontrada")
print(*max(candidates)[1:], sep="\n")
PY
}

# A fallback is safe only for the official repository: its publishing workflow
# marks every successful production publication (including RCs) as Latest, only
# after uploading its ZIP and checksums. Independently confirm Latest against the
# official public Atom release feed and all REST pages already read. On any
# disagreement, stop; never choose an older tag or an unverified asset.
web_release_manifest() {
  [ "$REPOSITORY" = "$OFFICIAL_REPOSITORY" ] && [ -z "$RELEASE_API" ] || return 1
  base="https://github.com/$OFFICIAL_REPOSITORY/releases"
  latest_url="$(curl_public --max-time 45 -o /dev/null -w '%{url_effective}' "$base/latest")" || return 1
  curl_public --max-time 45 "$base.atom" -o "$TMP_DIR/releases.atom" || return 1
  python3 - "$latest_url" "$base" "$TMP_DIR" "$page" >"$1" <<'PY'
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

latest_url, base, directory, failed_page = sys.argv[1:]
root = Path(directory)
pattern = re.compile(
    r"(?P<version>(?P<major>[0-9]+)\.(?P<minor>[0-9]+)"
    r"(?:\.(?P<patch>[0-9]+)|-rc(?P<rc>[1-9][0-9]*))?)"
    r"\.turbodecky-[A-Za-z0-9.-]+"
)
tag_prefix = base + "/tag/"

def parse_link(link):
    if not link.startswith(tag_prefix):
        return ""
    url = urlsplit(link)
    if url.scheme != "https" or url.netloc != "github.com" or url.query or url.fragment:
        return ""
    return link[len(tag_prefix):]

def rank(tag):
    version = pattern.fullmatch(tag)
    if not version:
        return None
    match = re.search(r"-run([0-9]+)-attempt([0-9]+)$", tag)
    return (int(version["major"]), int(version["minor"]), version["rc"] is None,
            int(version["patch"] or version["rc"] or 0),
            int(match[1]) if match else 0, int(match[2]) if match else 0)

latest = parse_link(latest_url)
if rank(latest) is None:
    raise SystemExit("ponteiro Latest do GitHub inválido")
ns = {"a": "http://www.w3.org/2005/Atom"}
feed_bytes = (root / "releases.atom").read_bytes()
if len(feed_bytes) > 5_000_000 or re.search(rb"<!\s*(DOCTYPE|ENTITY)", feed_bytes, re.I):
    raise SystemExit("feed público de releases inválido")
feed = ET.fromstring(feed_bytes)
if feed.tag != "{" + ns["a"] + "}feed":
    raise SystemExit("feed público de releases inválido")
tags = {parse_link(link.get("href", "")) for entry in feed.findall("a:entry", ns)
        for link in entry.findall("a:link", ns) if link.get("rel") == "alternate"}
if latest not in tags:
    raise SystemExit("feed público ainda não confirma a release marcada como Latest")
for index in range(1, int(failed_page)):
    data = json.loads((root / f"releases-{index}.json").read_text())
    if not isinstance(data, list):
        raise SystemExit("lista parcial de releases inválida")
    tags.update(item.get("tag_name", "") for item in data
                if not item.get("draft") and item.get("published_at"))
if any(rank(tag) is not None and rank(tag) >= rank(latest)
       for tag in tags if tag != latest):
    raise SystemExit("uma release concorrente ou mais nova não está marcada como Latest")
version = pattern.fullmatch(latest)
name = f"turbodecky-linux-{version['version']}.turbodecky.zip"
print(latest, name, f"{base}/download/{latest}/{name}", sep="\n")
PY
}

need curl
need python3
need mktemp
need sed

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/turbodecky-install.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT HUP INT TERM
chmod 755 "$TMP_DIR"

MANIFEST="$TMP_DIR/release-manifest.txt"
if ! api_release_manifest "$MANIFEST"; then
  case "$LIST_HTTP_ERROR" in
    403|429)
      if web_release_manifest "$MANIFEST"; then
        echo "turbodecky: API do GitHub respondeu HTTP $LIST_HTTP_ERROR; usando a release Latest confirmada pelo feed público." >&2
      else
        die "a API do GitHub respondeu HTTP $LIST_HTTP_ERROR e não foi possível confirmar a versão mais recente pelas releases públicas; nenhum pacote será instalado"
      fi
      ;;
    *)
      die "não foi possível selecionar a versão mais recente (incluindo RC); não haverá fallback para uma versão antiga"
      ;;
  esac
fi

RELEASE_TAG="$(sed -n '1p' "$MANIFEST")"
ASSET_NAME="$(sed -n '2p' "$MANIFEST")"
ASSET_URL="$(sed -n '3p' "$MANIFEST")"
[ -n "$RELEASE_TAG" ] || die "identificador da Release vazio"
[ -n "$ASSET_NAME" ] || die "nome do asset ZIP vazio"
[ -n "$ASSET_URL" ] || die "URL do asset ZIP vazia"

if [ -n "$LIST_HTTP_ERROR" ]; then
  ASSETS_HTML="$TMP_DIR/public-release-assets.html"
  curl_public --max-time 45 "https://github.com/$OFFICIAL_REPOSITORY/releases/expanded_assets/$RELEASE_TAG" \
    -o "$ASSETS_HTML" || die "não foi possível consultar os assets públicos da release Latest; nenhum pacote será instalado"
  ZIP_SHA256="$(python3 - "$ASSETS_HTML" "$ASSET_URL" <<'PY'
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

source = Path(sys.argv[1])
expected_url = sys.argv[2]
expected_path = urlsplit(expected_url).path
if source.stat().st_size > 2_000_000:
    raise SystemExit("lista pública de assets inválida")

class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.matches = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li":
            self.rows.append(([], []))
        elif self.rows:
            links, digests = self.rows[-1]
            if tag == "a" and attrs.get("href") in (expected_url, expected_path):
                links.append(attrs["href"])
            elif tag == "clipboard-copy":
                value = re.fullmatch(r"sha256:([a-fA-F0-9]{64})", attrs.get("value", ""))
                if value:
                    digests.append(value[1].lower())

    def handle_endtag(self, tag):
        if tag == "li" and self.rows:
            links, digests = self.rows.pop()
            if links:
                self.matches.append((links, digests))

page = Assets()
page.feed(source.read_text(encoding="utf-8"))
page.close()
if (len(page.matches) != 1 or len(page.matches[0][0]) != 1
        or len(page.matches[0][1]) != 1):
    raise SystemExit("checksum único do ZIP oficial não encontrado no asset público")
print(page.matches[0][1][0])
PY
)" || die "não foi possível validar o checksum publicado para o ZIP; nenhum pacote será instalado"
fi

if [ "${1:-}" = "--print-release" ]; then
  printf '%s\n' "$RELEASE_TAG"
  exit 0
fi
[ "$#" -eq 0 ] || die "uso: $0 [--print-release]"

need unzip
need find
need dpkg
need dpkg-deb
need dpkg-query
need apt-get
need wc
need tr
need sha256sum

ARCH="$(dpkg --print-architecture)"
[ "$ARCH" = amd64 ] || die "esta Release fornece pacotes amd64; arquitetura detectada: $ARCH"

if [ "$(id -u)" -eq 0 ]; then
  run_privileged() { "$@"; }
else
  need sudo
  run_privileged() { sudo "$@"; }
fi

ZIP_PATH="$TMP_DIR/$ASSET_NAME"
DEB_DIR="$TMP_DIR/packages"
mkdir -p "$DEB_DIR"
chmod 755 "$DEB_DIR"

echo "Release selecionada: $RELEASE_TAG"
echo "Baixando ZIP: $ASSET_NAME"
if [ -n "$ZIP_SHA256" ]; then
  curl_public "$ASSET_URL" -o "$ZIP_PATH" || die "falha ao baixar o asset ZIP"
  printf '%s  %s\n' "$ZIP_SHA256" "$ZIP_PATH" | sha256sum -c - ||
    die "o ZIP baixado não corresponde ao checksum publicado; nenhum pacote será instalado"
else
  # Explicit API overrides and private forks keep their existing credential path.
  curl_common "$ASSET_URL" -o "$ZIP_PATH" || die "falha ao baixar o asset ZIP"
fi
chmod 644 "$ZIP_PATH"
unzip -tq "$ZIP_PATH" || die "o ZIP baixado está inválido"
unzip -q "$ZIP_PATH" -d "$DEB_DIR"

find "$DEB_DIR" -type d -exec chmod 755 {} +
find "$DEB_DIR" -type f -name '*.deb' -exec chmod 644 {} +

if [ -f "$DEB_DIR/SHA256SUMS" ]; then
  (
    cd "$DEB_DIR"
    sha256sum --check SHA256SUMS
  ) || die "a verificação SHA-256 dos pacotes falhou"
fi

DEB_COUNT="$(find "$DEB_DIR" -type f -name '*.deb' | wc -l | tr -d '[:space:]')"
[ "$DEB_COUNT" -gt 0 ] || die "nenhum pacote .deb foi encontrado"
echo "Pacotes encontrados: $DEB_COUNT"

PACKAGE_LIST="$TMP_DIR/packages.txt"
find "$DEB_DIR" -type f -name '*.deb' -print | sort >"$PACKAGE_LIST"

# Compare the actual image and dm-crypt bytes, not just the Debian version:
# successive builds can publish the same version with different signing keys.
kernel_payload_hashes() {
  dpkg-deb --fsys-tarfile "$1" | python3 -c '
import hashlib, re, sys, tarfile
version = sys.argv[1]
image = "boot/vmlinuz-" + version
module = re.compile(r"(?:usr/)?lib/modules/" + re.escape(version)
                    + r"/kernel/drivers/md/dm-crypt\.ko(?:\.(?:gz|xz|zst))?$")
found = {}
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
    for member in archive:
        name = member.name[2:] if member.name.startswith("./") else member.name
        if name != image and not module.fullmatch(name):
            continue
        role = "image" if name == image else "dm-crypt"
        if role in found or not member.isfile():
            sys.exit("imagem ou módulo inválido ou duplicado no pacote")
        digest = hashlib.sha256()
        with archive.extractfile(member) as payload:
            for block in iter(lambda: payload.read(1048576), b""):
                digest.update(block)
        found[role] = (digest.hexdigest(), name)
if set(found) != {"image", "dm-crypt"}:
    sys.exit("imagem ou módulo dm-crypt ausente no pacote")
for digest, name in found.values():
    print(digest + "  /" + name)
' "$2"
}

installed_version() {
  dpkg-query -W -f='${db:Status-Status} ${Version}' "$1" 2>/dev/null || :
}

# ASSET_NAME is derived from the validated release tag, not from ZIP entries.
kernel_release="${ASSET_NAME#turbodecky-linux-}"
kernel_release="${kernel_release%.zip}"
expected_image="linux-image-$kernel_release"
image_package=
image_name=
image_version=
image_hashes="$TMP_DIR/kernel-payload.sha256"

# apt instala o conjunto local, resolve a ordem interna e baixa somente
# dependências externas necessárias.
set --
while IFS= read -r package; do
  [ -n "$package" ] || continue
  package_arch="$(dpkg-deb -f "$package" Architecture)"
  [ "$package_arch" = all ] || [ "$package_arch" = "$ARCH" ] ||
    die "arquitetura incompatível em $(basename "$package"): $package_arch"
  package_name="$(dpkg-deb -f "$package" Package)"
  # Older bundles include the config seed from the build work directory.
  # Its ZIP checksum was checked above; it is not an installable companion.
  if [ "${package##*/}" = generic-pc-baseline.deb ] &&
     [ "$package_name" != "$expected_image" ]; then
    case "$package_name" in linux-image-[0-9]*) continue ;; esac
  fi
  case "$package_name" in
    "$expected_image")
      [ -z "$image_package" ] || die "mais de uma cópia de $expected_image na Release"
      image_package="$package"
      image_name="$package_name"
      image_version="$(dpkg-deb -f "$package" Version)"
      ;;
    linux-image-[0-9]*-dbg) ;;
    linux-image-[0-9]*) die "imagem inesperada na Release: $package_name (esperada: $expected_image)" ;;
  esac
  set -- "$@" "$package"
done <"$PACKAGE_LIST"

[ "$#" -gt 0 ] || die "nenhum pacote válido foi encontrado"
[ -n "$image_package" ] || die "imagem esperada não encontrada na Release: $expected_image"
kernel_payload_hashes "$image_package" "$kernel_release" >"$image_hashes" ||
  die "não foi possível verificar o conteúdo de $image_name"
run_privileged apt-get install --no-remove -y "$@"
[ "$(installed_version "$image_name")" = "installed $image_version" ] ||
  die "o APT não instalou a versão selecionada de $image_name"
if ! run_privileged sha256sum --check --status "$image_hashes"; then
  echo "Reinstalando somente $image_name: os arquivos instalados diferem da Release."
  run_privileged apt-get install --no-remove --reinstall -y "$image_package"
  [ "$(installed_version "$image_name")" = "installed $image_version" ] &&
    run_privileged sha256sum --check --status "$image_hashes" ||
    die "a imagem ou o módulo instalado não corresponde à Release"
fi

# A new kernel release can carry the same tuning package version. Verify the
# idempotent host migration even when apt did not reconfigure that package.
run_privileged /usr/lib/gaming-swap/configure

if command -v update-grub >/dev/null 2>&1; then
  run_privileged update-grub
fi

echo "Instalação concluída. Reinicie e confirme com: uname -r"
