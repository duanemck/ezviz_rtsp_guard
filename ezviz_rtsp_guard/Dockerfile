ARG BUILD_FROM
FROM ${BUILD_FROM}

# Debian (glibc) rather than Alpine: Hikvision's SDK is a glibc binary.
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates libstdc++6 \
 && rm -rf /var/lib/apt/lists/*

COPY app /app
COPY run.sh /run.sh
RUN chmod +x /run.sh

CMD ["/run.sh"]
