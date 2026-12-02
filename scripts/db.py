"""Manage the embedded PostgreSQL server.

    python -m scripts.db status | start | stop | psql "select count(*) from incidents"
"""
import subprocess
import sys

from dna import config


def main(argv):
    cmd = argv[0] if argv else "status"
    import pgserver  # noqa: F401  (binaries live inside the package)
    from pgserver._commands import POSTGRES_BIN_PATH
    pg_ctl = str(POSTGRES_BIN_PATH / "pg_ctl")
    if cmd == "status":
        return subprocess.run([pg_ctl, "-D", str(config.PGDATA), "status"]).returncode
    if cmd == "start":
        from dna.db.session import embedded_server
        print(embedded_server().get_uri())
        return 0
    if cmd == "stop":
        return subprocess.run([pg_ctl, "-D", str(config.PGDATA), "stop", "-m", "fast"]).returncode
    if cmd == "psql":
        from dna.db.session import embedded_server
        srv = embedded_server()
        print(srv.psql(f"\\c {config.DB_NAME}\n" + " ".join(argv[1:]) + ";"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
