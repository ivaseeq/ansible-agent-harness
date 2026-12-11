FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN apt-get update && apt-get install -y --no-install-recommends openssh-server && rm -rf /var/lib/apt/lists/* \
    && useradd -m -p x reader && useradd -m -p x writer \
    && install -d -m 0755 -o writer -g writer /managed
COPY start.sh /start.sh
ENTRYPOINT ["/bin/sh", "/start.sh"]
