# Interactive emergency-sheet offer (end of installation) through a pseudo terminal: picks "save encrypted", types a password twice, checks the file (mode 600).
# Run on a server with a portal installation: sudo python3 tests/sheet_offer.py   (needs python3-pexpect; adjust cwd to the kit folder)
import json, os, pexpect, sys, time, glob
os.environ["TERM"]="xterm"
c = pexpect.spawn("python3", ["-c", "import json;from kit import sheet,ui;A=json.load(open('/opt/portal/answers.json'));ui.set_lang('en');sheet.offer(A)"], cwd="/home/tester/portal-kit", dimensions=(40,100), timeout=20)
time.sleep(2); c.send("\r")        # first menu entry: save encrypted
c.expect("Password for the file"); c.sendline("offer-test-pw1")
c.expect("Again"); c.sendline("offer-test-pw1")
c.expect(pexpect.EOF)
out = c.before.decode(errors="replace")
f = sorted(glob.glob("/opt/portal/sheet/*.enc"))
print("files:", [(os.path.basename(x), oct(os.stat(x).st_mode & 0o777), os.path.getsize(x) > 1000) for x in f])
print("copy-away hint shown:", "ANOTHER place" in out or "ANDEREN" in out)
