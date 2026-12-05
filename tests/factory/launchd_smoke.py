#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""macOS only, by hand: does stopping the factory's launchd job also stop a running agent? A throwaway launchd job
(label se.fm1.factory.smoketest) runs tools/factory.py's real _claude with a stand-in `claude` that only sleeps
(no agent, no network, no money); then `launchctl bootout`, as `tools/factory.py close --now` does. Passes if the
stand-in is gone afterwards (the agent runs in a session of its own, so only the dispatcher's signal handler can
take it down with the job).

  python3 tests/factory/launchd_smoke.py"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
LABEL = "se.fm1.factory.smoketest"


def main():
    if sys.platform != "darwin":
        raise SystemExit("launchd_smoke: macOS only")
    tmp = Path(tempfile.mkdtemp(prefix="factory-launchd-"))
    (tmp / "bin").mkdir()
    pidf = tmp / "agent.pid"
    (tmp / "bin" / "claude").write_text(f"#!/bin/sh\necho $$ > {pidf}\nexec sleep 600\n")
    (tmp / "bin" / "claude").chmod(0o755)
    (tmp / "job.py").write_text(f"""import os, sys
sys.path.insert(0, {str(FACTORY / 'tools')!r})
os.environ['FACTORY_HOME'] = {str(tmp / 'home')!r}
import factory
env = dict(os.environ, PATH={str(tmp / 'bin')!r} + ':/usr/bin:/bin')
print(factory._claude('builder', 'x', {str(tmp)!r}, env, [], {str(tmp)!r}, 1, 600, lambda: None), flush=True)
""")
    plist = tmp / f"{LABEL}.plist"
    plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key><array><string>{sys.executable}</string><string>{tmp / 'job.py'}</string></array>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{tmp / 'out.log'}</string>
  <key>StandardErrorPath</key><string>{tmp / 'out.log'}</string>
</dict></plist>
""")
    dom = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{dom}/{LABEL}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", dom, str(plist)], check=True)
    try:
        for _ in range(100):
            if pidf.exists() and pidf.read_text().strip():
                break
            time.sleep(0.1)
        else:
            raise SystemExit(f"launchd_smoke: the stand-in agent never started ({(tmp / 'out.log').read_text()})")
        agent = int(pidf.read_text())
        print(f"stand-in agent running: pid {agent}, in a session of its own: {os.getsid(agent) != os.getsid(0)}")
        subprocess.run(["launchctl", "bootout", f"{dom}/{LABEL}"], check=True)
        for _ in range(100):
            try:
                os.kill(agent, 0)
            except ProcessLookupError:
                print("ok: launchctl bootout stopped the dispatcher, and it stopped the agent")
                print((tmp / "out.log").read_text().strip())
                return
            time.sleep(0.1)
        os.kill(agent, 9)
        raise SystemExit("FAIL: the agent outlived the job")
    finally:
        subprocess.run(["launchctl", "bootout", f"{dom}/{LABEL}"], capture_output=True)


if __name__ == "__main__":
    main()
