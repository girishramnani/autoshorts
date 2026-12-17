"""Command line entry points.

  python -m app.cli run            # one full run now (use this from system cron if you prefer)
  python -m app.cli hash-password  # print a bcrypt hash for ADMIN_PASSWORD_HASH
"""
import getpass
import sys
import time

from . import db, pipeline


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "run":
        db.init()
        run_id = pipeline.start_run("cron")
        if run_id is None:
            print("A run is already in progress")
            return
        while pipeline.is_running():
            time.sleep(2)
        print(db.one("SELECT status, error FROM runs WHERE id=?", (run_id,)))
    elif cmd == "hash-password":
        import bcrypt
        pw = getpass.getpass("New dashboard password: ").encode()
        print(bcrypt.hashpw(pw, bcrypt.gensalt()).decode())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
