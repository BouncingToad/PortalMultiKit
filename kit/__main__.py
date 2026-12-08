import argparse
import sys

from . import wizard, install, ui


def main():
    p = argparse.ArgumentParser(prog="portal-setup")
    p.add_argument("--edit", action="store_true", help="go straight to the summary of saved answers")
    p.add_argument("--answers", help="JSON file with answers (merged over saved ones)")
    p.add_argument("--yes", action="store_true", help="with --answers: no questions, install directly")
    p.add_argument("--render-only", action="store_true", help="write the files but start nothing")
    a = p.parse_args()
    A = wizard.run(a)
    if a.render_only:
        ids = (1500, 1500)
        from .render import render
        render(A, install.STACK, ids)
        print("rendered to", install.STACK)
        return
    try:
        ok = install.install(A)
    except Exception as e:
        install.log(str(e), "!! ")
        print(ui.t("\nInstallation abgebrochen. Details im Protokoll; nach dem Beheben einfach erneut starten (jeder Schritt ist wiederholbar).",
                   "\nInstallation stopped. Details in the log; after fixing, simply run again (every step can be repeated)."))
        sys.exit(1)
    sys.exit(0 if ok else 3)


main()
