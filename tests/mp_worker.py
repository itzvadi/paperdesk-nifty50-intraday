"""Worker for tests/test_concurrency.py: one OS process acting on a temporary desk. Not a test module.

usage: python tests/mp_worker.py <data_dir> <expire|approve|open> <iso-now> <go-file> [ticket]

"open" calls the engine's fill step directly, without the desk lock that approve() takes, so the database's own
guard is the only thing between two processes and a duplicate position.
Waits for <go-file> so several workers start at the same moment, then does one operation and prints JSON.
"""
import json
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paperdesk.engine import Desk  # noqa: E402
from paperdesk.models import OpenEquity  # noqa: E402


def main(argv):
    data_dir, mode, now, go = argv[:4]
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    cfg["approval"] = {"required": True, "timeout_minutes": 5}
    cfg["data"] = {"source": "kite"}
    cfg["market"]["index_token"] = 256265
    cfg["selection"] = {"only_setup": "orb15"}
    fixed = datetime.fromisoformat(now)
    desk = Desk(data_dir, cfg, lambda: fixed)
    deadline = time.time() + 20
    while not Path(go).exists() and time.time() < deadline:
        time.sleep(0.0005)
    try:
        if mode == "expire":
            desk._expire_old()
            out = {"ok": True}
        elif mode == "open":
            ticket = int(argv[4])
            decision = OpenEquity.model_validate_json(
                desk.db.execute("SELECT decision FROM tickets WHERE id=?", (ticket,)).fetchone()["decision"])
            out = {"ok": True, "result": desk._open(decision, ticket=ticket)["status"]}
        else:
            out = {"ok": True, "result": desk.approve(int(argv[4]))["status"]}
    except Exception as e:  # a lost race is reported, not hidden
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1:])
