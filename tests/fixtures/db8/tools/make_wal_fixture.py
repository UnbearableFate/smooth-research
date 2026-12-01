import os, signal, sys
from pathlib import Path
from latticedb import Database
from smooth_research.store import Tx
from smooth_research.util import now_utc

path = Path(sys.argv[1])
db = Database(path)
db.open()
txn_cm = db.write()
txn = txn_cm.__enter__()
tx = Tx(txn, True, "wal-fixture")
meta = tx.meta()
tx.event("fixture.wal", None, "a transaction committed and still in the write-ahead log when the process was killed")
tx.set_meta(data_version=meta["data_version"] + 1, updated_at=now_utc())
txn.commit()
os.kill(os.getpid(), signal.SIGKILL)
