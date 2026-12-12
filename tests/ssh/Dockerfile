FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS ssh
RUN apt-get update && apt-get install -y --no-install-recommends openssh-server && rm -rf /var/lib/apt/lists/* \
    && useradd --badname -m -p x test.reader+fixture && useradd -m -p x t.dzhaparov \
    && install -d -m 0755 -o t.dzhaparov -g t.dzhaparov /managed
COPY start.sh /start.sh
ENTRYPOINT ["/bin/sh", "/start.sh"]

FROM ssh AS minimal-python
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/* && ! /usr/bin/python3 -c 'import ensurepip' && rm -f /usr/local/bin/python /usr/local/bin/python3 /usr/local/bin/python3.13
ADD --checksum=sha256:3965fd7b3f140e5cb3890f44787ed5803c9fcc88b3065d39a1bb603bb5f9a01a https://github.com/pypa/virtualenv/releases/download/21.12.1/virtualenv.pyz /opt/test-packages/virtualenv.pyz
ADD --checksum=sha256:4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274 https://files.pythonhosted.org/packages/b7/ce/149a00dd41f10bc29e5921b496af8b574d8413afcd5e30dfa0ed46c2cc5e/six-1.17.0-py2.py3-none-any.whl /opt/test-packages/six-1.17.0-py2.py3-none-any.whl
ADD --checksum=sha256:8abb2f1d86890a2dfb989f9a77cfcfd3e47c2a354b01111771326f8aa26e0254 https://files.pythonhosted.org/packages/d9/5a/e7c31adbe875f2abbb91bd84cf2dc52d792b5a01506781dbcf25c91daf11/six-1.16.0-py2.py3-none-any.whl /opt/test-packages/six-1.16.0-py2.py3-none-any.whl
RUN chmod 0644 /opt/test-packages/*

FROM ssh AS default
