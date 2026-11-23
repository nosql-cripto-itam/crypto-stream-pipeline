#!/bin/bash
# Cada nodo escucha CQL en un puerto distinto (19041..19043) DENTRO del contenedor y lo publica
# igual en 127.0.0.1. Así el puerto anunciado en system.peers_v2 es alcanzable desde el host.
set -euo pipefail
: "${CB_NATIVE_PORT:?falta CB_NATIVE_PORT}"
sed -i "s/^native_transport_port: .*/native_transport_port: ${CB_NATIVE_PORT}/" /etc/cassandra/cassandra.yaml
grep -q "^native_transport_port: ${CB_NATIVE_PORT}$" /etc/cassandra/cassandra.yaml
exec /usr/local/bin/docker-entrypoint.sh "$@"
