"""Dialogs for the setup wizard: whiptail when available, plain text prompts otherwise. German or English.

Every call takes the text in both languages as t("Deutsch", "English"); the wizard sets the language once.
"""
import os
import shutil
import subprocess
import sys

LANG = "de"
STEP = ""      # shown in every dialog title, e.g. "Schritt 4/8: Domain"
_WT = shutil.which("whiptail") if sys.stdin.isatty() and os.environ.get("PORTAL_PLAIN") != "1" else None
def _hh():
    """Dialog height: the terminal's height minus a margin (at least 15 lines)."""
    return max(15, shutil.get_terminal_size((80, 24)).lines - 3)


def _ww():
    """Dialog width: the terminal's width minus a margin, at most 110 columns (at least 60)."""
    return max(60, min(shutil.get_terminal_size((80, 24)).columns - 4, 110))


def _hw():
    return str(_hh()), str(_ww())


def _need(text):
    """Lines the text needs inside the dialog (long lines wrap), plus room for borders and the button."""
    w = _ww() - 6
    return sum(max(1, -(-len(l) // w)) for l in text.split("\n")) + 6


class Back(Exception):
    """The user pressed Cancel/Back: the caller goes one step back (or to the summary)."""


def set_lang(lang):
    global LANG
    LANG = "en" if lang == "en" else "de"


def set_step(text):
    global STEP
    STEP = text


def _title(extra=None):
    return "Portal Setup" + (" - " + STEP if STEP else "") + (" - " + extra if extra else "")


def t(de, en):
    return en if LANG == "en" else de


def _btn():
    return ["--ok-button", t("Weiter", "Next"), "--cancel-button", t("Zurück", "Back")]


def _wt(args):
    r = subprocess.run([_WT, "--title", _title()] + args, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        raise Back()
    return r.stderr.strip()


def info(text, title=None):
    if _WT:
        need, avail = _need(text), _hh()
        if need <= avail:               # fits: a plain box, Enter closes it
            subprocess.run([_WT, "--title", _title(title), "--msgbox", text, str(max(need, 8)), str(_ww())])
        else:                           # too long: scroll with the arrow keys; Tab moves to OK
            hint = t("[ Langer Text: mit den Pfeiltasten weiterlesen. Zum Schließen: Tab, dann Enter ]\n\n", "[ Long text: keep reading with the arrow keys. To close: Tab, then Enter ]\n\n")
            subprocess.run([_WT, "--title", _title(title), "--scrolltext", "--msgbox", hint + text, str(avail), str(_ww())])
    else:
        print("\n" + (f"== {STEP} ==\n" if STEP else "") + ("== " + title + " ==\n" if title else "") + text + "\n")
        input(t("[Enter] weiter ", "[Enter] continue "))


def yesno(text, default=True):
    if _WT:
        args = ["--yes-button", t("Ja", "Yes"), "--no-button", t("Nein", "No")]
        if not default:
            args.append("--defaultno")
        r = subprocess.run([_WT, "--title", _title()] + args + ["--yesno", text, *_hw()])
        return r.returncode == 0
    d = t("J/n", "Y/n") if default else t("j/N", "y/N")
    while True:
        a = input(f"\n{('== ' + STEP + ' ==' + chr(10)) if STEP else ''}{text}\n[{d}, b={t('zurück', 'back')}] ").strip().lower()
        if a == "b":
            raise Back()
        if a == "":
            return default
        if a in ("j", "y", "ja", "yes"):
            return True
        if a in ("n", "nein", "no"):
            return False


def ask(text, default="", secret=False, validate=None):
    """Free text. validate(value) returns an error text or None."""
    while True:
        if _WT:
            v = _wt(_btn() + ["--passwordbox" if secret else "--inputbox", text, *_hw()] + ([] if secret else [default]))
        else:
            import getpass
            p = f"\n{('== ' + STEP + ' ==' + chr(10)) if STEP else ''}{text}\n" + (f"[{default}] " if default and not secret else "> ")
            v = getpass.getpass(p) if secret else input(p)
            if v.strip().lower() == "b" and not secret:
                raise Back()
            v = v.strip() or default
        err = validate(v) if validate else None
        if not err:
            return v
        info(err, t("Eingabe prüfen", "Check your input"))


def choose(text, options, default=None):
    """options: list of (key, label). Returns the key."""
    if _WT:
        args = []
        for k, label in options:
            args += [k, label, "ON" if k == default else "OFF"]
        return _wt(_btn() + ["--radiolist", text, *_hw(), str(min(len(options), _hh() - 8))] + args)
    print("\n" + (f"== {STEP} ==\n" if STEP else "") + text)
    for i, (k, label) in enumerate(options, 1):
        print(f"  {i}) {label}" + ("  *" if k == default else ""))
    while True:
        a = input(t("Nummer (Enter = *, b = zurück): ", "Number (Enter = *, b = back): ")).strip()
        if a == "b":
            raise Back()
        if a == "" and default:
            return default
        if a.isdigit() and 1 <= int(a) <= len(options):
            return options[int(a) - 1][0]


def choose_many(text, options, selected):
    """options: list of (key, label). Returns the list of chosen keys."""
    if _WT:
        args = []
        for k, label in options:
            args += [k, label, "ON" if k in selected else "OFF"]
        out = _wt(_btn() + ["--separate-output", "--checklist", text, *_hw(), str(min(len(options), _hh() - 8))] + args)
        return [l for l in out.splitlines() if l]
    print("\n" + text)
    for i, (k, label) in enumerate(options, 1):
        print(f"  {i:2}) [{'x' if k in selected else ' '}] {label}")
    a = input(t("Nummern mit Komma (Enter = so lassen, - = keine, b = zurück): ",
                "Numbers, comma separated (Enter = keep, - = none, b = back): ")).strip()
    if a == "b":
        raise Back()
    if a == "":
        return list(selected)
    if a == "-":
        return []
    keys = []
    for p in a.replace(" ", "").split(","):
        if p.isdigit() and 1 <= int(p) <= len(options):
            keys.append(options[int(p) - 1][0])
    return keys


def menu(text, items, default=None):
    """items: list of (key, label). Plain menu (no radio buttons), used by the summary."""
    if _WT:
        args = []
        for k, label in items:
            args += [k, label]
        extra = ["--default-item", default] if default else []
        return _wt(["--ok-button", t("Auswählen", "Select"), "--cancel-button", t("Abbrechen", "Cancel")] + extra
                   + ["--menu", text, *_hw(), str(min(len(items), _hh() - 8))] + args)
    return choose(text, items, default)
