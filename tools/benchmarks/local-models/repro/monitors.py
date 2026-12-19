"""Start or stop the two outbound-connection monitors by hand (the round entry scripts do this themselves).

  python3 -I monitors.py start RUN_DIR [round12|round3] [--socket-control]
  python3 -I monitors.py stop RUN_DIR
  python3 -I monitors.py count RUN_DIR

start copies ../scripts/monitor/ into RUN_DIR and starts, from there: the blocking proxy on 127.0.0.1:18888
(tripwire_proxy.py, logs the first line of every request to proxy.log and answers 403), the PID-list wrapper
(mon_wrap.sh or mon_wrap_round3.sh) and the socket monitor (connmon.sh, lsof every 0.2 s over the listed
process trees, non-loopback sockets to connmon.log). It then runs the proxy positive control, and the socket
positive control only with --socket-control (that one opens a real TCP connection to 1.1.1.1:443).

What the monitors do not see: a connection shorter than about 0.2 s that ignores the proxy settings, DNS lookups
(made by the operating system's resolver), and any process outside the monitored trees.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lm_common as lm  # noqa: E402


def main(argv):
    if len(argv) >= 2 and argv[0] == "start":
        run_dir = lm.make_run_dir(argv[1], "monitors")
        mode = argv[2] if len(argv) > 2 and argv[2] in ("round12", "round3") else "round12"
        lm.start_monitors(run_dir, mode)
        pid_file = "pids_harness.txt" if mode == "round3" else "pids_codex.txt"
        c = lm.run_controls(run_dir, pid_file, "--socket-control" in argv)
        print("monitors running in %s; controls: %s" % (run_dir, json.dumps(c)))
        return 0 if c["proxy"] and c["socket"] is not False else 1
    if len(argv) == 2 and argv[0] == "stop":
        print("stopped" if lm.stop_monitors(os.path.abspath(argv[1])) else "no running monitors recorded there")
        return 0
    if len(argv) == 2 and argv[0] == "count":
        print(json.dumps(lm.network_row(os.path.abspath(argv[1]), "", "", "", {})))
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
