#!/bin/bash
# Test of kit/deps.sh without touching the system: every tool is a stub in a private PATH, apt-get and systemctl only write a log
# (an "installed" docker.io creates the docker stub, so the re-check after installing can pass). Run as any user:  bash tests/deps_test.sh
set -u
cd "$(dirname "$0")/.."
KIT=$(pwd); T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
ok=0; bad=0
chk() { if [ "$2" = 1 ]; then echo "PASS $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); [ -f "$T/out" ] && sed 's/^/     | /' "$T/out" | head -30; fi; }
yes1() { "$@" && echo 1 || echo 0; }

# coreutils the script itself needs (everything else must come from the stubs)
mkdir -p "$T/core"; for c in head tr cut readlink dirname grep cat sed chmod bash; do ln -sf "$(command -v $c)" "$T/core/$c"; done
echo "dummy CA" > "$T/ca.crt"
osr() { printf 'ID=%s\nID_LIKE="%s"\nVERSION_ID="%s"\n' "$1" "$2" "$3" > "$T/os-release"; }

stub() {  # stub NAME [BODY]
  printf '#!/bin/bash\n%s\n' "${2:-echo \"$1 1.0\"}" > "$T/bin/$1"; chmod +x "$T/bin/$1"
}
docker_stub() {  # docker with working daemon and compose
  stub docker 'case "$1" in --version) echo "Docker version 27.5.1";; info) exit 0;; compose) [ "${2:-}" = version ] && echo "Docker Compose version 2.33.0";; esac'
}
setup_bins() {  # setup_bins [nodocker] [nocompose] [oldpy] [noapt]
  rm -rf "$T/bin"; mkdir -p "$T/bin"; : > "$T/apt.log"; : > "$T/sysctl.log"
  for c in whiptail curl openssl crontab tar gzip ip flock; do stub $c; done
  if [[ " $* " == *" oldpy "* ]]; then stub python3 '[ "$1" = --version ] && echo "Python 3.7.3"; [ "$1" = -c ] && exit 1; exit 0'
  else stub python3 '[ "$1" = --version ] && echo "Python 3.12.3"; exit 0'; fi
  [[ " $* " == *" nodocker "* ]] || docker_stub
  if [[ " $* " == *" nocompose "* ]]; then stub docker 'case "$1" in --version) echo "Docker version 27.5.1";; info) exit 0;; compose) exit 1;; esac'; fi
  if [[ " $* " != *" noapt "* ]]; then
    stub apt-get "echo \"\$*\" >> '$T/apt.log'; if [[ \" \$* \" == *\" docker.io \"* ]]; then cat > '$T/bin/docker' <<'EOS'
#!/bin/bash
case \"\$1\" in --version) echo 'Docker version 27.5.1';; info) exit 0;; compose) [ \"\${2:-}\" = version ] && echo 'Docker Compose version 2.33.0';; esac
EOS
chmod +x '$T/bin/docker'; fi; exit 0"
  fi
  stub systemctl "echo \"\$*\" >> '$T/sysctl.log'"
}
run() {  # run MODE SCOPE [args] ; stdin from $INPUT ; env from caller
  env -i PATH="$T/bin:$T/core" HOME="$T" PORTAL_LANG="${L:-en}" DEPS_OS_RELEASE="$T/os-release" DEPS_CA_FILE="$T/ca.crt" \
      PORTAL_STACK="$T/none" ${TTY:+DEPS_ASSUME_TTY=1} /bin/bash "$KIT/kit/deps.sh" "$@" < <(printf '%s' "${INPUT:-}") > "$T/out" 2>&1
  echo $? > "$T/rc"
}
rc() { cat "$T/rc"; }
has() { grep -qF -- "$1" "$T/out"; }

# 1 everything present
osr ubuntu debian 24.04; setup_bins; run check setup
chk "all present: exit 0 and 'Everything required is present'" $(yes1 [ "$(rc)" = 0 ] && has "Everything required is present")

# 2 Docker missing on Ubuntu: check lists packages, changes nothing
setup_bins nodocker; run check setup
chk "check: exit 1 when docker is missing" $(yes1 [ "$(rc)" = 1 ])
chk "check: names docker.io and docker-compose-v2 (Ubuntu)" $(yes1 has "apt-get install -y docker.io docker-compose-v2")
chk "check: mentions enabling the docker service" $(yes1 has "systemctl enable --now docker")
chk "check: explains where Docker comes from" $(yes1 has "not from Docker's own repository")
chk "check: no apt-get call" $(yes1 [ ! -s "$T/apt.log" ])

# 3 ensure without a terminal and without --install-deps: refuses, changes nothing
run ensure setup
chk "ensure, no terminal: exit 1, nothing installed" $(yes1 [ "$(rc)" = 1 ] && has "nothing changed" && [ ! -s "$T/apt.log" ])

# 4 ensure with a terminal, answer N (and empty answer = default No)
TTY=1 INPUT=$'n\n' run ensure setup
chk "answer n: exit 1, nothing installed" $(yes1 [ "$(rc)" = 1 ] && has "Nothing changed." && [ ! -s "$T/apt.log" ])
TTY=1 INPUT=$'\n' run ensure setup
chk "empty answer = No: nothing installed" $(yes1 [ "$(rc)" = 1 ] && [ ! -s "$T/apt.log" ])

# 5 answer y: installs, enables the service, re-check passes
TTY=1 INPUT=$'y\n' run ensure setup
chk "answer y: apt-get update + install docker.io docker-compose-v2" $(yes1 grep -q "^update" "$T/apt.log" && grep -q "install -y -qq docker.io docker-compose-v2" "$T/apt.log")
chk "answer y: systemctl enable --now docker" $(yes1 grep -q "enable --now docker" "$T/sysctl.log")
chk "answer y: re-check passes, exit 0" $(yes1 [ "$(rc)" = 0 ] && has "Checking again:" && has "Everything required is present")

# 6 unattended consent: --install-deps without a terminal
setup_bins nodocker; run ensure setup --install-deps
chk "--install-deps without terminal installs and re-checks green" $(yes1 [ "$(rc)" = 0 ] && grep -q docker.io "$T/apt.log")

# 7 only compose missing on Debian 13 -> package docker-compose; Debian 12 -> official repository hint, no package
osr debian "" 13; setup_bins nocompose; run check setup
chk "Debian 13: compose package is docker-compose" $(yes1 has "apt-get install -y docker-compose")
osr debian "" 12; setup_bins nocompose; run check setup
chk "Debian 12: no compose package, points to Docker's repository" $(yes1 has "docs.docker.com/engine/install/debian" && ! has "apt-get install")

# 8 not an apt system: never installs, even with --install-deps
osr fedora "" 41; setup_bins nodocker noapt; run ensure setup --install-deps
chk "non-apt system: exit 1, lists packages, installs nothing" $(yes1 [ "$(rc)" = 1 ] && has "the kit installs nothing here" && has "docker.io")

# 9 python too old: reported, not 'fixed' with a package
osr ubuntu debian 24.04; setup_bins oldpy; run check render
chk "python 3.7: reported as too old, no python3 package offered" $(yes1 [ "$(rc)" = 1 ] && has "too old" && ! has "install -y python3")

# 10 scopes: render needs only python3; doctor lists the optional print tool without failing
setup_bins nodocker; run check render
chk "render scope ignores missing docker" $(yes1 [ "$(rc)" = 0 ])
setup_bins; run check doctor
chk "doctor: missing lp/lpr listed as optional, still exit 0" $(yes1 [ "$(rc)" = 0 ] && grep -qE "^  optional +lp/lpr" "$T/out")
stub lp; run check doctor
chk "doctor: lp present -> ok line" $(yes1 [ "$(rc)" = 0 ] && grep -qE "^  ok +lp/lpr" "$T/out")

# 11 German output
setup_bins nodocker; L=de run check setup
chk "German: FEHLT and 'Befehl zum Installieren'" $(yes1 has "FEHLT" && has "Befehl zum Installieren")

# 12 the entry points use it
chk "portal-setup and portal-ctl call kit/deps.sh" $(yes1 grep -q "kit/deps.sh ensure" portal-setup && grep -q "kit/deps.sh ensure" portal-ctl && grep -q "doctor" portal-ctl)

echo "SUMMARY $ok/$((ok+bad)) passed"; [ "$bad" = 0 ]
