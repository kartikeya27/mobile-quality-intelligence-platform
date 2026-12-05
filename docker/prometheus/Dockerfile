FROM golang@sha256:ce59b41415e2524ae99926fe1f37ce48ba8c194dcbd2a56a65436cdcefa2bd34 AS builder

ENV GOTOOLCHAIN=local
ENV CGO_ENABLED=0
ENV GOMAXPROCS=4
ENV GOFLAGS=-p=2
ENV GOMEMLIMIT=4GiB

WORKDIR /src

RUN git clone --depth 1 --branch v3.16.0 https://github.com/prometheus/prometheus.git .

RUN test "$(git rev-parse HEAD)" = "e2e28adeee2c5883d000fc82aca6008cfbf7e96d"

RUN go version

RUN go get golang.org/x/net@v0.62.0 && go mod tidy && go mod verify

RUN test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = "v0.62.0"

# Download and verify official upstream UI assets.
RUN curl -fsSL --retry 3 -o /tmp/prometheus-ui.tar.gz https://github.com/prometheus/prometheus/releases/download/v3.16.0/prometheus-web-ui-3.16.0.tar.gz

RUN echo "000a45231f6dd22a5703218aad3ee11da125c8a44d1824a27670416c07531001  /tmp/prometheus-ui.tar.gz" | sha256sum -c -

RUN mkdir -p /tmp/prometheus-ui && tar -xzf /tmp/prometheus-ui.tar.gz -C /tmp/prometheus-ui

RUN test -d /tmp/prometheus-ui/static && find /tmp/prometheus-ui/static -name index.html -print

# Use upstream asset compression and Go embedding.
RUN PREBUILT_ASSETS_STATIC_DIR=/tmp/prometheus-ui/static bash scripts/compress_assets.sh

RUN test -s web/ui/embed.go && grep -q 'go:embed' web/ui/embed.go

RUN go test -mod=readonly -tags builtinassets ./web/ui

# Compile both binaries with the patched dependency.
RUN go build -mod=readonly -trimpath -tags netgo,builtinassets -ldflags="-X github.com/prometheus/common/version.Version=3.16.0-mqi.1 -X github.com/prometheus/common/version.Revision=e2e28adeee2c5883d000fc82aca6008cfbf7e96d" -o /src/prometheus ./cmd/prometheus

RUN go build -mod=readonly -trimpath -tags netgo,builtinassets -ldflags="-X github.com/prometheus/common/version.Version=3.16.0-mqi.1 -X github.com/prometheus/common/version.Revision=e2e28adeee2c5883d000fc82aca6008cfbf7e96d" -o /src/promtool ./cmd/promtool

RUN go version -m /src/prometheus && go version -m /src/promtool

RUN for binary in /src/prometheus /src/promtool; do go version -m "$binary" | awk '$1 == "dep" && $2 == "golang.org/x/net" && $3 == "v0.62.0" {found=1} END {exit !found}' || exit 1; done

FROM prom/prometheus@sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06

COPY --from=builder /src/prometheus /bin/prometheus
COPY --from=builder /src/promtool /bin/promtool

LABEL org.opencontainers.image.title="MQI Hardened Prometheus"
LABEL io.mqi.security.remediation="CVE-2026-78661"
LABEL io.mqi.security.x-net-version="v0.62.0"
