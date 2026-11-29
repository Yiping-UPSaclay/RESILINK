# tippecanoe (felt/tippecanoe), built from a pinned release tag: vector tiles -> PMTiles (blueprint §7).
# Used by `resilink tiles build` through `docker compose run --rm tippecanoe ...`; reads FlatGeobuf under /data.
FROM ubuntu:24.04 AS build
ARG TIPPECANOE_TAG=2.79.0
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential ca-certificates git libsqlite3-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${TIPPECANOE_TAG} https://github.com/felt/tippecanoe.git /src \
    && make -C /src -j"$(nproc)" \
    && make -C /src install PREFIX=/opt/tippecanoe

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends libsqlite3-0 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/tippecanoe /usr/local
USER ubuntu
WORKDIR /data
ENTRYPOINT ["tippecanoe"]
