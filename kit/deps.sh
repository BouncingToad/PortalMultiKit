#!/bin/bash
# Dependency check for portal-setup and portal-ctl. Bash on purpose: it has to work before python3 is there.
#
#   kit/deps.sh check  <scope>                   list what is present/missing; exit 0 = all required present, 1 = something missing
#   kit/deps.sh ensure <scope> [--install-deps]  same list; if something required is missing, ask "install now? [y/N]" (default No).
#                                                No, no terminal, or not an apt system: change nothing, print the command, exit 1.
#                                                --install-deps: install without asking (the explicit consent for unattended runs)
# scopes:  setup    everything the installer needs (python3 >= 3.9, whiptail, curl, CA certificates, openssl, cron, tar, gzip, iproute2,
#                   flock, Docker engine + compose v2)
#          ctl      what portal-ctl needs day to day (python3, curl, cron, tar, gzip, iproute2, flock, Docker + compose)
#          render   python3 only (portal-setup --render-only)
#          encrypt  ctl + openssl (portal-ctl secrets --encrypt)
#          doctor   setup + optional tools (lp for portal-ctl secrets --print)
#
# Nothing is ever installed without a "y" typed by a person or --install-deps. Packages come from the distribution's own repository
# (apt). Docker is the distribution package docker.io (+ the compose v2 plugin), not Docker's own repository.
# Test hooks (tests/deps_test.sh): DEPS_OS_RELEASE, DEPS_CA_FILE, DEPS_ASSUME_TTY=1, PORTAL_LANG.
set -uo pipefail

MODE=${1:-check}; SCOPE=${2:-setup}; shift 2 2>/dev/null || true
FORCE=0
for a in "$@"; do [ "$a" = "--install-deps" ] && FORCE=1; done
PY_MIN_MAJ=3; PY_MIN_MIN=9
OSR=${DEPS_OS_RELEASE:-/etc/os-release}
CA=${DEPS_CA_FILE:-/etc/ssl/certs/ca-certificates.crt}
HERE=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)

L=${PORTAL_LANG:-}
if [ -z "$L" ]; then
  ANS=${PORTAL_STACK:-/opt/portal}/answers.json
  if [ -r "$ANS" ] && grep -q '"lang": *"en"' "$ANS"; then L=en
  elif [ -r "$ANS" ] && grep -q '"lang": *"de"' "$ANS"; then L=de
  else case "${LANG:-}" in de*) L=de ;; *) L=en ;; esac; fi
fi
t() { if [ "$L" = de ]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

os_id=""; os_like=""; os_ver=""
if [ -r "$OSR" ]; then
  os_id=$(. "$OSR"; echo "${ID:-}"); os_like=$(. "$OSR"; echo "${ID_LIKE:-}"); os_ver=$(. "$OSR"; echo "${VERSION_ID:-}")
fi
is_ubuntu() { [ "$os_id" = ubuntu ] || [[ " $os_like " == *" ubuntu "* ]]; }
is_apt() { command -v apt-get >/dev/null 2>&1 && { [ "$os_id" = debian ] || [ "$os_id" = ubuntu ] || [ "$os_id" = raspbian ] || [[ "$os_like" == *debian* ]]; }; }
compose_pkg() {
  if is_ubuntu; then echo docker-compose-v2
  elif [ "$os_id" = debian ] && [ "${os_ver%%.*}" -lt 13 ] 2>/dev/null; then echo ""     # Debian 12 only has compose v1 (see below)
  else echo docker-compose; fi                                                            # Debian 13+: docker-compose is v2 (plugin)
}

# ---- the checks: name | test | version | apt package | required(1)/optional(0) | scopes
ver1() { "$@" 2>&1 | head -1 | tr -s ' ' | cut -c1-60; }
py_ok() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c "import sys; sys.exit(0 if sys.version_info[:2] >= ($PY_MIN_MAJ, $PY_MIN_MIN) else 1)" 2>/dev/null
}
have() { command -v "$1" >/dev/null 2>&1; }
docker_running() { have docker && docker info >/dev/null 2>&1; }
compose_ok() { have docker && docker compose version >/dev/null 2>&1; }
have_print() { have lp || have lpr; }      # own function: "||" would break the "|"-separated ITEMS fields

ITEMS=(
  "python3|py_ok|ver1 python3 --version|python3|1|setup ctl render encrypt doctor"
  "whiptail|have whiptail|ver1 whiptail --version|whiptail|1|setup doctor"
  "curl|have curl|ver1 curl --version|curl|1|setup ctl encrypt doctor"
  "ca-certificates|test -s $CA|echo $CA|ca-certificates|1|setup doctor"
  "openssl|have openssl|ver1 openssl version|openssl|1|setup encrypt doctor"
  "cron|have crontab|echo crontab|cron|1|setup ctl encrypt doctor"
  "tar|have tar|ver1 tar --version|tar|1|setup ctl encrypt doctor"
  "gzip|have gzip|ver1 gzip --version|gzip|1|setup ctl encrypt doctor"
  "ip (iproute2)|have ip|ver1 ip -V|iproute2|1|setup ctl encrypt doctor"
  "flock|have flock|ver1 flock --version|util-linux|1|setup ctl encrypt doctor"
  "docker|have docker|ver1 docker --version|docker.io|1|setup ctl encrypt doctor"
  "docker daemon|docker_running|echo running|@service|1|setup ctl encrypt doctor"
  "docker compose v2|compose_ok|ver1 docker compose version|@compose|1|setup ctl encrypt doctor"
  "lp/lpr (secrets --print)|have_print|echo present|cups-client|0|doctor"
)

missing_pkgs=(); missing_req=0; start_docker=0; no_pkg=(); py_old=0
printf '%s\n' "$(t "Abhängigkeiten prüfen ($SCOPE)" "Checking dependencies ($SCOPE)")"
for it in "${ITEMS[@]}"; do
  IFS='|' read -r name test vcmd pkg req scopes <<<"$it"
  [[ " $scopes " == *" $SCOPE "* ]] || continue
  if eval "$test" >/dev/null 2>&1; then
    printf '  ok       %-26s %s\n' "$name" "$(eval "$vcmd" 2>/dev/null)"
    continue
  fi
  tag=$([ "$req" = 1 ] && t "FEHLT   " "MISSING " || t "optional" "optional")
  case "$pkg" in
    @service) note=$(t "läuft nicht: systemctl enable --now docker" "not running: systemctl enable --now docker"); start_docker=1 ;;
    @compose) pkg=$(compose_pkg); if [ -n "$pkg" ]; then note="$(t "Paket" "package") $pkg"
              else note=$(t "Debian 12 hat kein compose v2: Docker aus dem offiziellen Repo (docs.docker.com/engine/install/debian)" \
                            "Debian 12 has no compose v2: use Docker's official repository (docs.docker.com/engine/install/debian)"); no_pkg+=("$name"); fi ;;
    python3) if have python3; then
               note="$(t "zu alt" "too old"): $(ver1 python3 --version), $(t "nötig" "needed") >= $PY_MIN_MAJ.$PY_MIN_MIN ($(t "neueres System nötig" "needs a newer OS"))"
               py_old=1; no_pkg+=("$name"); pkg=""
             else note="$(t "Paket" "package") python3"; fi ;;
    *) note="$(t "Paket" "package") $pkg" ;;
  esac
  printf '  %s %-26s %s\n' "$tag" "$name" "$note"
  if [ "$req" = 1 ]; then
    missing_req=1
    [ -n "$pkg" ] && [ "${pkg:0:1}" != "@" ] && [[ " ${missing_pkgs[*]:-} " != *" $pkg "* ]] && missing_pkgs+=("$pkg")
  fi
done
# installing docker.io starts the service by itself; the separate "daemon" line then needs no extra step
[[ " ${missing_pkgs[*]:-} " == *" docker.io "* ]] && start_docker=1

[ "$missing_req" = 0 ] && { printf '%s\n' "$(t "Alles Nötige ist vorhanden." "Everything required is present.")"; exit 0; }

cmd=""
[ "${#missing_pkgs[@]}" -gt 0 ] && cmd="apt-get update && apt-get install -y ${missing_pkgs[*]}"
[ "$start_docker" = 1 ] && cmd="${cmd:+$cmd && }systemctl enable --now docker"
echo
if [ "${#no_pkg[@]}" -gt 0 ]; then
  printf '%s %s\n' "$(t "Nicht per Paket lösbar:" "Not fixable with a package:")" "${no_pkg[*]}"
fi
if ! is_apt; then
  printf '%s\n' "$(t "Kein Debian/Ubuntu-System (apt): das Kit installiert hier nichts. Bitte selbst installieren (Debian-Paketnamen): " \
                     "Not a Debian/Ubuntu system (apt): the kit installs nothing here. Please install yourself (Debian package names): ")${missing_pkgs[*]:-}"
  exit 1
fi
[ -z "$cmd" ] && exit 1
if [[ " ${missing_pkgs[*]} " == *" docker.io "* ]]; then
  t "Docker: Paket docker.io (+ compose-Plugin) aus dem Repository deiner Distribution, nicht aus Dockers eigenem Repo. Es richtet einen
Systemdienst ein (dockerd, läuft als root, startet beim Booten) und eine Gruppe 'docker'. Andere Docker-Installationen bitte vorher selbst prüfen.
" "Docker: package docker.io (+ the compose plugin) from your distribution's repository, not from Docker's own repository. It adds a system
service (dockerd, runs as root, starts at boot) and a group 'docker'. If you already use Docker from elsewhere, check that first.
"
fi
printf '%s\n  %s\n' "$(t "Befehl zum Installieren:" "Command to install:")" "$cmd"
[ "$MODE" = check ] && exit 1
if [ "$FORCE" != 1 ]; then
  if [ ! -t 0 ] && [ "${DEPS_ASSUME_TTY:-0}" != 1 ]; then
    printf '%s\n' "$(t "Keine Rückfrage möglich (kein Terminal): nichts geändert. Selbst ausführen oder mit --install-deps erlauben." \
                       "Cannot ask (no terminal): nothing changed. Run it yourself or allow it with --install-deps.")"
    exit 1
  fi
  printf '%s' "$(t "Jetzt installieren? [j/N] " "Install now? [y/N] ")"
  read -r ans || ans=""
  case "$ans" in y|Y|yes|j|J|ja) ;; *) printf '%s\n' "$(t "Nichts geändert." "Nothing changed.")"; exit 1 ;; esac
fi
printf '%s\n' "$(t "Installiere ..." "Installing ...")"
if [ "${#missing_pkgs[@]}" -gt 0 ]; then
  apt-get update -qq || exit 1
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing_pkgs[@]}" || exit 1
fi
[ "$start_docker" = 1 ] && { systemctl enable --now docker || true; }
printf '%s\n' "$(t "Erneute Prüfung:" "Checking again:")"
exec bash "$HERE/kit/deps.sh" check "$SCOPE"     # bash explicitly: the file may have lost its x bit (zip, copy)
