"""List the files the TPDC FTP login stored in ~/.config/psdb/tdm_keys.env currently holds (retries while the servers are full).
Run on Albedo: python hpc/tpdc_peek.py      (credentials are read by hpc/tpdc_ftp_fetch.py's loader and never printed)"""
import time

import tpdc_ftp_fetch as T

u, p = T.load("TPDC_FTP_USER"), T.load("TPDC_FTP_PASSWORD")
for attempt in range(15):
    for h in T.HOSTS:
        try:
            f = T.connect(h, 6201, u, p)
        except Exception as e:                      # noqa: BLE001  busy server (421) or refused login: try the other, then wait
            last = T.red(e)[:100]
            continue
        for rel, size in T.walk(f):
            print(h, "|", T.red(rel), "|", f"{size / 1e9:.3f} GB")
        raise SystemExit(0)
    time.sleep(20)
print("not reachable:", last)
raise SystemExit(1)
