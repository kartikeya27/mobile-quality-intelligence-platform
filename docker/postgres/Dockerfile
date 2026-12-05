# Candidate only: do not attach the existing database volume until validated.
ARG POSTGRES_BASE=postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d
FROM ${POSTGRES_BASE}
RUN set -eux; \
    apk upgrade --no-cache; \
    apk add --no-cache su-exec; \
    test -x /sbin/su-exec; \
    test -f /usr/local/bin/gosu; \
    grep -q 'gosu postgres' /usr/local/bin/docker-entrypoint.sh; \
    rm /usr/local/bin/gosu

RUN set -eux; \
    ln -s /sbin/su-exec /usr/local/bin/gosu; \
    test "$(gosu postgres id -u)" = "$(id -u postgres)"; \
    test "$(gosu postgres id -g)" = "$(id -g postgres)"; \
    postgres --version | grep -E 'PostgreSQL\) 16\.'
