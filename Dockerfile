FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS compat
WORKDIR /opt/harness
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r requirements.lock
ADD --checksum=sha256:5ff232cf69492a991f2a0990dbb23ef25a600b7e9209de6e33377a6ff08a8a29 https://galaxy.ansible.com/api/v3/plugin/ansible/content/published/collections/artifacts/ansible-posix-2.1.0.tar.gz /tmp/ansible-posix-2.1.0.tar.gz
RUN --network=none ansible-galaxy collection install --offline --no-deps -p /opt/collections /tmp/ansible-posix-2.1.0.tar.gz && rm /tmp/ansible-posix-2.1.0.tar.gz
COPY pyproject.toml README.md LICENSE ./
COPY ansible_agent_harness ansible_agent_harness
RUN pip install --no-deps --no-build-isolation . && mkdir -p /etc/ansible && touch /etc/ansible/ansible.cfg
RUN mkdir -p /usr/share/ansible/roles && ln -s /usr/local/lib/python*/site-packages/ansible_agent_harness/roles/harness_remote_venv /usr/share/ansible/roles/ && test -f /usr/share/ansible/roles/harness_remote_venv/tasks/main.yml
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1 ANSIBLE_CONFIG=/etc/ansible/ansible.cfg ANSIBLE_NOCOLOR=1 ANSIBLE_COLLECTIONS_PATH=/opt/collections
USER 65532:65532
ENTRYPOINT ["ansible-harness"]

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS current
WORKDIR /opt/harness
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r requirements.lock
COPY pyproject.toml README.md LICENSE ./
COPY ansible_agent_harness ansible_agent_harness
RUN pip install --no-deps --no-build-isolation . && mkdir -p /etc/ansible /opt/collections && touch /etc/ansible/ansible.cfg
RUN mkdir -p /usr/share/ansible/roles && ln -s /usr/local/lib/python*/site-packages/ansible_agent_harness/roles/harness_remote_venv /usr/share/ansible/roles/ && test -f /usr/share/ansible/roles/harness_remote_venv/tasks/main.yml
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1 ANSIBLE_CONFIG=/etc/ansible/ansible.cfg ANSIBLE_NOCOLOR=1 ANSIBLE_COLLECTIONS_PATH=/opt/collections
USER 65532:65532
ENTRYPOINT ["ansible-harness"]

FROM current AS current-ssh
USER root
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/* \
    && echo 'harness:x:65532:65532:Harness:/tmp/home:/bin/sh' >> /etc/passwd
USER 65532:65532

FROM current AS default
