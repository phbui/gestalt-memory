#!/bin/bash
# seal-mounts.sh <uid> — hide the host's live Unix sockets from a sealed test run (round 14, edge E3, EDGE-109, R10-S2).
#
# suite-parallel.sh runs it in inner.sh, as root of the run's private user and mount namespace, before it drops back to
# the real uid. A path-based Unix socket crosses a network namespace, so before this the run reached the live tmux
# server, the seats' inbox sockets under /run/user/<uid>, the WSL interop socket (Windows programs) and the docker
# daemon. Each folder below gets an empty tmpfs over it, and each socket file directly under /run gets /dev/null bound
# over it, so a connect fails. The masks live only in the run's mount namespace. Exit 98 when a mask fails, which the
# runner reports as a sealing failure rather than a test result.
set -u
u="${1:?usage: seal-mounts.sh <uid>}"
for d in "/tmp/tmux-$u" "/run/user/$u" /run/WSL /run/containerd /run/docker /run/tmux; do
  [ -d "$d" ] || continue
  mount -t tmpfs -o size=1m,mode=0755 tmpfs "$d" || { echo "seal-mounts: tmpfs over $d failed" >&2; exit 98; }
done
for s in /run/*.sock /run/*/*.sock; do
  [ -S "$s" ] || continue
  mount --bind /dev/null "$s" || { echo "seal-mounts: /dev/null over $s failed" >&2; exit 98; }
done
exit 0
