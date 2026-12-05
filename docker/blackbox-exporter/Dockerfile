FROM golang@sha256:ce59b41415e2524ae99926fe1f37ce48ba8c194dcbd2a56a65436cdcefa2bd34 AS builder

ENV GOTOOLCHAIN=local
ENV CGO_ENABLED=0
ENV GOMAXPROCS=4

WORKDIR /src

RUN git clone --depth 1 --branch v0.29.1 https://github.com/prometheus/blackbox_exporter.git .

RUN test "$(git rev-parse HEAD)" = "ad91668339ca265f460c23fc422a27ba6d788db9"

RUN go version

RUN go get golang.org/x/net@v0.62.0 && go mod tidy && go mod verify

RUN test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = "v0.62.0"

RUN go test -mod=readonly ./config

RUN go build -mod=readonly -trimpath -ldflags="-X github.com/prometheus/common/version.Version=0.29.1-mqi.1 -X github.com/prometheus/common/version.Revision=ad91668339ca265f460c23fc422a27ba6d788db9" -o /src/blackbox_exporter .

RUN go version -m /src/blackbox_exporter

RUN go version -m /src/blackbox_exporter | awk '$1 == "dep" && $2 == "golang.org/x/net" && $3 == "v0.62.0" {found=1} END {exit !found}'

FROM prom/blackbox-exporter@sha256:ea1c7aa3ef3f307cd03e85f34abb604478ccb90b567fc690da0cd9776da76b13

COPY --from=builder /src/blackbox_exporter /bin/blackbox_exporter

LABEL org.opencontainers.image.title="MQI Hardened Blackbox Exporter"
LABEL io.mqi.security.remediation="CVE-2026-78661"
LABEL io.mqi.security.x-net-version="v0.62.0"
