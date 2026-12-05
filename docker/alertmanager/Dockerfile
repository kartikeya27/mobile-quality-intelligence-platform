FROM node@sha256:49f7adaf9f1574bc45c20ea317139b39a59d7e758d0e93745e112fd85cb42623 AS node-tools

FROM golang@sha256:ce59b41415e2524ae99926fe1f37ce48ba8c194dcbd2a56a65436cdcefa2bd34 AS builder

COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=node-tools /usr/local/lib/node_modules /usr/local/lib/node_modules

RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

ENV GOTOOLCHAIN=local
ENV GOMAXPROCS=4
ENV CGO_ENABLED=0

WORKDIR /src

RUN git clone --depth 1 --branch v0.35.1 \
    https://github.com/prometheus/alertmanager.git .

RUN test "$(git rev-parse HEAD)" = \
    "cc2a702d3833dcdb115465827b2820cdef8a0a38"

RUN go version && node --version && npm --version

RUN go get golang.org/x/net@v0.62.0 \
    && go mod tidy \
    && go mod verify \
    && git diff -- go.mod go.sum

RUN test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = "v0.62.0"

# Reuse verified upstream release UI assets.
RUN curl -fsSL --retry 3 -o /tmp/alertmanager-ui.tar.gz https://github.com/prometheus/alertmanager/releases/download/v0.35.1/alertmanager-web-ui-0.35.1.tar.gz

RUN echo "c1d5fc13bcfe8acac52993ce77378f60507c04a933182feb99524f948d6b1dd4  /tmp/alertmanager-ui.tar.gz" | sha256sum -c -

RUN mkdir -p /src/ui/app && tar -xzf /tmp/alertmanager-ui.tar.gz -C /src/ui/app

RUN find /src/ui/app/dist -name 'index.html*' -print

RUN for ui in elm mantine; do \
    test -s "/src/ui/app/dist/$ui/index.html.gz" && \
    test -s "/src/ui/app/dist/$ui/index.html.br" && \
    gzip -t "/src/ui/app/dist/$ui/index.html.gz" && \
    echo "PASS: Compressed $ui UI assets validated" \
    || exit 1; done

# Validate embedded UI assets and compile patched binaries.
RUN go test -mod=readonly ./ui

RUN go build -mod=readonly -trimpath -tags netgo -ldflags="-X github.com/prometheus/common/version.Version=0.35.1-mqi.1 -X github.com/prometheus/common/version.Revision=cc2a702d3833dcdb115465827b2820cdef8a0a38" -o /src/alertmanager ./cmd/alertmanager

RUN go build -mod=readonly -trimpath -tags netgo -ldflags="-X github.com/prometheus/common/version.Version=0.35.1-mqi.1 -X github.com/prometheus/common/version.Revision=cc2a702d3833dcdb115465827b2820cdef8a0a38" -o /src/amtool ./cmd/amtool

RUN test -x /src/alertmanager && test -x /src/amtool

RUN go version -m /src/alertmanager \
    && go version -m /src/amtool

RUN for binary in /src/alertmanager /src/amtool; do \
    go version -m "$binary" | \
    awk '$1 == "dep" && $2 == "golang.org/x/net" && $3 == "v0.62.0" {found=1} END {exit !found}' \
    || exit 1; done

FROM quay.io/prometheus/alertmanager@sha256:03d4e362b9948eee910802ddac55f9175b320862a2de1fdef5206c3213875a09

COPY --from=builder /src/alertmanager /bin/alertmanager
COPY --from=builder /src/amtool /bin/amtool

LABEL org.opencontainers.image.title="MQI Hardened Alertmanager"
LABEL io.mqi.security.remediation="CVE-2026-78661"
LABEL io.mqi.security.x-net-version="v0.62.0"
