# pg-backup image for r2-backup.yaml: pg_dumpall + age (PQC) + rclone (crypt -> R2). The owner builds and pushes it out-of-band.
# Pin the multi-arch manifest list digest of alpine:3.25. Renovate bumps this pin.
FROM alpine:3.25@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
# postgresql18-client ships pg_dumpall/psql. age 1.4.0 is post-quantum by default. rclone lags upstream by days in apk.
RUN apk add --no-cache ca-certificates postgresql18-client age rclone
# Run as nobody. The job writes only to the /tmp emptyDir.
USER 65534:65534
