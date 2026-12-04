# SPDX-License-Identifier: GNU GENERAL PUBLIC LICENSE Version 3
#
# Copyright (c) 2027 James Wong. This file is part of James Wong.
# is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# James Wong is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with James Wong.  If not, see <https://www.gnu.org/licenses/>.
#
# IMPORTANT: Any software that fully or partially contains or uses materials
# covered by this license must also be released under the GNU GPL license.
# This includes modifications and derived works.
#

#####################################################
### STAGE 1: Build Base with System Dependencies  ###
#####################################################
ARG RUST_BUILDER_IMAGE=registry.cn-shenzhen.aliyuncs.com/wl4g/rust:1.99.1-slim
ARG RUNTIME_IMAGE=debian:trixie-slim
FROM ${RUST_BUILDER_IMAGE} AS base

ARG BUILD_MIRROR_URL=http://deb.debian.org
ARG DEBIAN_FRONTEND=noninteractive
ARG BUILD_JOBS=2
ENV CARGO_BUILD_JOBS=${BUILD_JOBS} CARGO_INCREMENTAL=0

# Set up fast APT sources and such as:
#   Debian Official Default: http://deb.debian.org
#   Alibaba Cloud Internal: http://mirrors.cloud.aliyuncs.com
#   Alibaba Cloud External: http://mirrors.aliyun.com
#
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" no_proxy="${NO_PROXY:-}" && \
    . /etc/os-release && \
    rm -f /etc/apt/sources.list.d/debian.sources && \
    echo "deb ${BUILD_MIRROR_URL}/debian ${VERSION_CODENAME} main contrib non-free non-free-firmware" > /etc/apt/sources.list && \
    echo "deb ${BUILD_MIRROR_URL}/debian-security ${VERSION_CODENAME}-security main contrib non-free non-free-firmware" >> /etc/apt/sources.list && \
    echo "deb ${BUILD_MIRROR_URL}/debian ${VERSION_CODENAME}-updates main contrib non-free non-free-firmware" >> /etc/apt/sources.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        pkg-config \
        cmake \
        protobuf-compiler \
        libprotobuf-dev \
        libssl-dev \
        libcurl4-openssl-dev \
        curl \
        ca-certificates \
        python3-dev \
        python3 \
        libpython3-dev \
        && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

ARG TARGETARCH
RUN set -eu; arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "$arch" in amd64) checksum=fb5d12662fde6eeff36ac4ccacbf3abed96b0ee2de07afdde4edb14e613aee24 ;; arm64) checksum=c4d4be8e80082b7eaa411e3e231d62cf05d01cddfef59b0d01006a7901e11ee4 ;; *) exit 1 ;; esac; \
    curl -fsSL --retry 3 "https://get.helm.sh/helm-v3.17.0-linux-${arch}.tar.gz" -o /tmp/helm.tar.gz; \
    echo "$checksum  /tmp/helm.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/helm.tar.gz -C /tmp; install -m 0755 "/tmp/linux-${arch}/helm" /usr/local/bin/helm; \
    rm -rf /tmp/helm.tar.gz "/tmp/linux-${arch}"

# Set working directory
WORKDIR /usr/src/app

################################################
### STAGE 2: Build Application Binary          ###
################################################
FROM base AS builder

ARG PROJECT_NAME=sigbot
ARG BUILD_ARGS=""
ARG BUILD_TAG
ARG BUILD_COMMIT_ID
ARG SOURCE_DATE_EPOCH
ARG CARGO_CLEAN_AFTER_BUILD=false
ENV BUILD_TAG=${BUILD_TAG} BUILD_COMMIT_ID=${BUILD_COMMIT_ID} SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}

ARG TARGETARCH

# Copy all source code and project files
COPY deploy/helm/sigbot/charts/redis-cluster-8.8.2.tgz ./deploy/helm/sigbot/charts/redis-cluster-8.8.2.tgz
COPY benchmarks ./benchmarks
COPY build ./build
COPY etc ./etc
COPY migration ./migration
COPY src ./src
COPY Cargo.toml Cargo.lock ./


# Compile real sources, including patched/vendor crates. Cache mounts survive a
# failed build without substituting dummy workspace code for build dependencies.
RUN --mount=type=cache,id=sigbot-cargo-registry,target=/usr/local/cargo/registry \
    --mount=type=cache,id=sigbot-cargo-git,target=/usr/local/cargo/git \
    --mount=type=cache,id=sigbot-target-${TARGETARCH},target=/usr/src/app/target \
    set -eu; find src benchmarks build migration -type f -exec touch {} +; \
    size=$(du -sk target 2>/dev/null | cut -f1); \
    if [ "${size:-0}" -gt 20971520 ]; then cargo clean --release; fi; \
    cargo fetch --locked --target "$(rustc -vV | sed -n 's/^host: //p')" && \
    CARGO_NET_OFFLINE=true cargo build --locked --release ${BUILD_ARGS} -p sigbot-cmd --bins && \
    install -m 0755 target/release/${PROJECT_NAME} /usr/local/cargo/bin/${PROJECT_NAME} && \
    if [ "${CARGO_CLEAN_AFTER_BUILD}" = true ]; then cargo clean --release; fi

#################################################
### STAGE 3: Runtime Image                    ###
#################################################
FROM ${RUNTIME_IMAGE}
ARG BUILD_PYPI_INDEX_URL=https://pypi.org/simple

# Build project metadata labels.
ARG PROJECT_NAME=sigbot
ARG PROJECT_REPO="https://github.com/sigbot-labs/sigbot-core"
ARG PROJECT_DESC="Sigbot - An Open Source Multi-Strategy, AI-driven Fast Trading Bot written in Rust."
ARG PROJECT_MAINTAINER="James Wong<jameswong1376@gmail.com>"
ARG BUILD_COMMIT_ID=""
ARG BUILD_BRANCH=""
ARG BUILD_TAG=""
ARG BUILD_TIME=""
# Build args configuration.
ARG DEBIAN_FRONTEND=noninteractive
ARG BUILD_MIRROR_URL=http://deb.debian.org
ARG BUILD_ARGS=""

LABEL maintainer="${PROJECT_MAINTAINER}" \
      description="${PROJECT_DESC}" \
      org.opencontainers.image.title=${PROJECT_NAME} \
      org.opencontainers.image.source=${PROJECT_REPO} \
      org.opencontainers.image.revision=${BUILD_COMMIT_ID} \
      org.opencontainers.image.version=${BUILD_TAG} \
      org.opencontainers.image.created=${BUILD_TIME} \
      build.repo.url=${PROJECT_REPO} \
      build.repo.commit=${BUILD_COMMIT_ID} \
      build.repo.branch=${BUILD_BRANCH} \
      build.repo.tag=${BUILD_TAG} \
      build.deps.mirror.url=${BUILD_MIRROR_URL}

# Install runtime dependencies
COPY src/component/strategy/runner/requirements.txt /tmp/strategy-requirements.txt
COPY --from=base /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" no_proxy="${NO_PROXY:-}" && \
    . /etc/os-release && \
    rm -f /etc/apt/sources.list.d/debian.sources && \
    echo "deb ${BUILD_MIRROR_URL}/debian ${VERSION_CODENAME} main contrib non-free non-free-firmware" > /etc/apt/sources.list && \
    echo "deb ${BUILD_MIRROR_URL}/debian-security ${VERSION_CODENAME}-security main contrib non-free non-free-firmware" >> /etc/apt/sources.list && \
    echo "deb ${BUILD_MIRROR_URL}/debian ${VERSION_CODENAME}-updates main contrib non-free non-free-firmware" >> /etc/apt/sources.list && \
    apt-get -o Acquire::https::CaInfo=/etc/ssl/certs/ca-certificates.crt update && \
    apt-get -o Acquire::https::CaInfo=/etc/ssl/certs/ca-certificates.crt install -y --no-install-recommends \
        tini \
        libssl3t64 \
        ca-certificates \
        postgresql-client \
        python3 \
        python3-pip \
        libpython3.13 \
        && \
    pip3 install --no-cache-dir --break-system-packages --index-url "${BUILD_PYPI_INDEX_URL}" \
        -r /tmp/strategy-requirements.txt \
        && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Create non-root user for security
RUN groupadd -g 1000 ${PROJECT_NAME} && \
    useradd -u 1000 -g ${PROJECT_NAME} ${PROJECT_NAME} && \
    mkdir -p /app/config /app/data && \
    chown -R ${PROJECT_NAME}:${PROJECT_NAME} /app

# Copy the application binary
COPY --from=base /usr/local/bin/helm /usr/local/bin/helm
COPY --from=builder /usr/local/cargo/bin/${PROJECT_NAME} /usr/local/bin/${PROJECT_NAME}
RUN test -n "$(/usr/local/bin/${PROJECT_NAME} --version)"

# Copy configuration.
COPY --from=builder /usr/src/app/etc /app/config
COPY --from=builder /usr/src/app/migration /app/migration

# Setup working directory
WORKDIR /app
USER 1000:1000
ENV SIGBOT_CFG_PATH=/app/config/sigbot.yaml

# Set the run entrypoint using tini as init
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/usr/local/bin/sigbot"]

# Default command if none provided
CMD ["api", "--config", "/app/config/sigbot.yaml"]
