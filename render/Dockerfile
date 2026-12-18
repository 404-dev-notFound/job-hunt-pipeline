# Render image: minimal TeX Live + poppler + Python stdlib watcher. Runs with network_mode: none.
# Base image pinned by digest; Debian package versions come from that release.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        latexmk \
        poppler-utils \
        python3 \
        texlive-fonts-recommended \
        texlive-latex-base \
        texlive-latex-extra \
        texlive-latex-recommended \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 0700 /var/spool/jhp
COPY watcher.py texpolicy.py /opt/render/
USER 10001:10001
CMD ["python3", "/opt/render/watcher.py"]
