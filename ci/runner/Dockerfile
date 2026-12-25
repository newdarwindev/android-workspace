# Existing upstream runner account, with no new accounts or system services.
FROM ghcr.io/actions/actions-runner@sha256:c42d2486c3e48af611257202bf1616cceaa916d5b56d5a1c84a5a138d206e84f AS tools
USER root
COPY download.sh /opt/aw/download.sh
RUN bash /opt/aw/download.sh
COPY extract.sh /opt/aw/extract.sh
RUN bash /opt/aw/extract.sh
COPY prepare.sh /opt/aw/prepare.sh
RUN bash /opt/aw/prepare.sh
USER runner
WORKDIR /home/runner
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8
RUN id -u | grep -qx 1001 && command -v xvfb-run && command -v makensis && command -v flatpak && \
    python3 -c 'import cairo, gi, Xlib; gi.require_version("Vte", "2.91"); from gi.repository import Vte'
