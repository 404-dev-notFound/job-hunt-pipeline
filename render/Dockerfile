# Render image: minimal TeX Live + poppler + Python stdlib watcher. Runs with network_mode: none.
# Base image pinned by digest; Debian package versions come from that release.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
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
COPY watcher.py texpolicy.py pdfcheck.py /opt/render/
USER 10001:10001
CMD ["python3", "/opt/render/watcher.py"]
