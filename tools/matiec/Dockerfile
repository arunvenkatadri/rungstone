FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential autoconf automake libtool flex bison && rm -rf /var/lib/apt/lists/*
# Pinned OpenPLC_v3 commit (its utils/matiec_src is the compiler the runtime uses). To move it, change the ARG
# and rerun the migration tests' MatIEC compile.
ARG OPENPLC_COMMIT=b5d41356dab4aeadca0dd7ca64ba542f870b595d
RUN git init -q /src && cd /src && git remote add origin https://github.com/thiagoralves/OpenPLC_v3 \
 && git sparse-checkout set utils/matiec_src \
 && git fetch -q --depth 1 --filter=blob:none origin "$OPENPLC_COMMIT" && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$OPENPLC_COMMIT" \
 && git log -1 --format='%H %cd' > /matiec_commit
RUN cd /src/utils/matiec_src && autoreconf -i && ./configure && make -j4 && cp iec2c /usr/local/bin/ && cp -r lib /matiec_lib
WORKDIR /work
