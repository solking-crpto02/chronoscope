# Hosted public demo of the Chronoscope web app (simulated data, read-only).
# Local use does not need Docker: see README.md.
#   docker build -t chronoscope-demo .
#   docker run --rm -p 8750:8750 chronoscope-demo
FROM python:3.12-slim
WORKDIR /app
COPY host/ /app/host/
COPY samples/ /app/samples/
ENV PYTHONPATH=/app/host PYTHONUNBUFFERED=1 PORT=8750
RUN useradd --system --uid 10001 chronoscope
USER chronoscope
EXPOSE 8750
CMD ["sh", "-c", "exec python -m chronoscope serve --demo showcase --public --host 0.0.0.0 --port ${PORT}"]
