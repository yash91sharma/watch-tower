# Traefik for the WT Docker tests: JSON access log on stdout, as the README tells the
# admin to set. The routes are in wt.yaml (file provider), so Traefik needs no Docker access.
FROM traefik:v3.1.2
COPY wt.yaml /etc/traefik/wt.yaml
HEALTHCHECK --interval=2s --timeout=2s --start-period=1s --retries=1 CMD ["traefik", "healthcheck", "--ping"]
CMD ["traefik", "--ping", "--entrypoints.web.address=:80", "--providers.file.filename=/etc/traefik/wt.yaml", "--accesslog=true", "--accesslog.format=json"]
