# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Usługa zgłoszeń diagnostycznych i podglądu konsoli na żywo strony wgrywania (za nginx strony: /api/diag, /api/live/).
FROM python:3.12-alpine
RUN mkdir /data && chown 65534:65534 /data
COPY diag_server.py /app/diag_server.py
USER 65534:65534
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python3", "-I", "/app/diag_server.py"]
