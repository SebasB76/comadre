#!/bin/sh
# Installed as /usr/local/bin/comadre. Coolify's terminal opens a root shell, and a file root writes into /opt/data is
# one the gateway (user hermes) cannot read: run as hermes instead.
set -- /opt/comadre/.venv/bin/comadre "$@"
[ "$(id -u)" = 0 ] && set -- /command/s6-setuidgid hermes "$@"
HOME=/opt/data exec "$@"
