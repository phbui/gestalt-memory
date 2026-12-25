# Check-In Reference

## Probes

| Item | How to observe it |
|---|---|
| Session tasks and agents | The task list and the agent notifications already in context. Re-read, do not recall |
| Watchers this session armed | `watch-run list`. Only the watchers this session armed are its own |
| Dispatches | `dispatch-log` entry and the probe command it names |
| Long jobs on a host | The log or flag file the job writes, pulled with a single read command |
| Files delivered | `ls -l` of the output path. Print its `file://` link |

## Layout

1. Overall state in one sentence.
2. Done, with the evidence.
3. Running, with the progress line and the time since it last moved.
4. Blocked, with the named blocker.
5. The decision the user must make, last, when one exists.

A status with nothing running says so in one sentence.
