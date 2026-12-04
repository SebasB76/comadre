#!/command/with-contenv sh
# Installed as /etc/cont-init.d/019-comadre: after Hermes' own setup, before its profile reconciler.
# A failed step must not stop the container, or nobody could open a shell in it to fix the cause.
s6-setuidgid hermes /opt/comadre/deploy/boot.sh || echo "[comadre] boot.sh failed: see the lines above" >&2
exit 0
