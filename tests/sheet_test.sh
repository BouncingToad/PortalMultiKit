#!/bin/bash
# Emergency-sheet test (run on a server with a portal installation, as root, in the kit folder). Prints counts and PASS/FAIL only, never secret values.
cd "$(dirname "$0")/.."
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
ok=0; bad=0
chk() { if [ "$2" = "1" ]; then echo "PASS $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
# secret values that must NOT appear in info / masked output (every generated password/key of .env, 12+ chars)
grep -E '^(NC_ADMIN_PASS|IMMICH_ADMIN_PASS|PIHOLE_PASS|TECH_ADMIN_PASS|QBIT_PASS|TM_PASS|KUMA_PASS|VW_ADMIN_TOKEN|AK_SECRET_KEY|AK_PG_PASS|SONARR_API_KEY|OIDC_SECRET_[A-Z_]+|PAPERLESS_ADMIN_PASS)=' /opt/portal/.env | cut -d= -f2- | awk 'length>=12' > $T/vals
N=$(wc -l < $T/vals); echo "secret values to look for: $N"
leak() { n=0; while read -r v; do grep -qF -- "$v" "$1" && n=$((n+1)); done < $T/vals; echo $n; }
./portal-ctl info > $T/info.txt 2>&1;                     chk "info runs and has commands"           $(grep -q "portal-ctl recover" $T/info.txt && echo 1 || echo 0)
chk "info contains no secret value (leaks: $(leak $T/info.txt))" $([ "$(leak $T/info.txt)" = 0 ] && echo 1 || echo 0)
./portal-ctl secrets > $T/masked.txt 2>&1;                chk "secrets on screen are masked (leaks: $(leak $T/masked.txt))" $([ "$(leak $T/masked.txt)" = 0 ] && grep -q '\*\*\*\*\*\*\*\*' $T/masked.txt && echo 1 || echo 0)
./portal-ctl secrets --save $T/plain.txt >/dev/null 2>&1; chk "--save is mode 600" $([ "$(stat -c %a $T/plain.txt)" = 600 ] && echo 1 || echo 0)
L=$(leak $T/plain.txt);                                   chk "--save holds the real values ($L of $N found)" $([ "$L" -ge $((N*9/10)) ] && echo 1 || echo 0)
PORTAL_SHEET_PASSWORD='test-pass-123' ./portal-ctl secrets --encrypt $T/sheet.enc >/dev/null 2>&1
chk "--encrypt is mode 600 and not readable text (leaks: $(leak $T/sheet.enc))" $([ "$(stat -c %a $T/sheet.enc)" = 600 ] && [ "$(leak $T/sheet.enc)" = 0 ] && echo 1 || echo 0)
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in $T/sheet.enc -pass pass:test-pass-123 > $T/dec.txt 2>/dev/null
chk "--encrypt round trip equals the plain sheet (ignoring the time line)" $([ "$(tail -n +3 $T/dec.txt | md5sum)" = "$(tail -n +3 $T/plain.txt | md5sum)" ] && echo 1 || echo 0)
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in $T/sheet.enc -pass pass:wrong-pass-999 >/dev/null 2>&1; chk "wrong password does not decrypt" $([ $? -ne 0 ] && echo 1 || echo 0)
./portal-ctl secrets --html $T/p.html >/dev/null 2>&1;    chk "--html is mode 600 and valid page" $([ "$(stat -c %a $T/p.html)" = 600 ] && grep -q "<pre>" $T/p.html && echo 1 || echo 0)
chk "sheet lists the restore steps for every database" $([ "$(grep -c pg_restore $T/plain.txt)" -ge 3 ] && echo 1 || echo 0)
echo "SUMMARY $ok/$((ok+bad)) passed"
