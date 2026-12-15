# Disposable agent container: Python, git and one pinned Claude Code binary. No credentials inside.
#   docker build -t craftsman-bench container/
FROM python:3.13-slim@sha256:23b1477718ab33f0a4ce93553ba085a09ac7ea65171c7f4af028a9aca223ab5d
RUN apt-get update -qq && apt-get install -qq -y --no-install-recommends git ca-certificates procps \
    && rm -rf /var/lib/apt/lists/* && useradd -u 1000 -m agent
ADD --checksum=sha256:de4bc35db98b4fe09ebfb22ef405aa2f713b6fb51789540b82af90d765c34874 --chmod=755 \
    https://downloads.claude.ai/claude-code-releases/2.1.347/linux-arm64/claude /usr/local/bin/claude
USER agent
ENV DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
