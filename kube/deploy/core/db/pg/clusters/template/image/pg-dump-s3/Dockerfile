# pg-backup image for r2-backup.yaml: pg_dumpall + age (PQC) + rclone (crypt -> R2). The owner builds and pushes it out-of-band.
# Pin the multi-arch manifest list digest of alpine:3.25. Renovate bumps this pin.
FROM alpine:3.25@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
# postgresql18-client ships pg_dumpall/psql. age 1.4.0 is post-quantum by default. rclone lags upstream by days in apk.
RUN apk add --no-cache ca-certificates catatonit=0.2.1-r0 postgresql18-client=18.7-r1 age=1.4.0-r0 rclone=1.76.0-r0
RUN useradd -u 1000 -g 1000 --home-dir /data backup
# Run as nobody. The job writes only to the /tmp emptyDir.
USER backup:backup
WORKDIR /data

ENV HOME=/data
ENV AGE_PQC_REQUIRED="YES"
# required
ENV PGHOST=
ENV PGPORT="5432"
ENV PGUSER="postgres"
# required
ENV PGPASSWORD=
# required if not dumpall
ENV PGDATABASE=

ENV DUMP_GLOBAL_ARGS="--verbose --clean --if-exists --no-password"
ENV DUMP_SINGLE_ARGS="--format=c --no-owner"
ENV DUMP_ALL_ARGS=

ENTRYPOINT ["/bin/sh", "-ec"]
CMD ["set -o pipefail; { if [ \"${DUMPALL}\" = true ]; then pg_dumpall ${DUMP_GLOBAL_ARGS} ${DUMP_ALL_ARGS}; else pg_dump ${DUMP_GLOBAL_ARGS} ${DUMP_SINGLE_ARGS}; fi; } | age --recipient \"${AGE_RECIPIENT}\" | rclone rcat \"crypt:pg-${PG_APP_NAME}/$(date -u +%Y%m%dT%H%M%SZ).sql.age\""]
