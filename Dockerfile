FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/* && useradd -u 10001 -m vault && mkdir /data && chown vault:vault /data
WORKDIR /app
COPY --chmod=0644 VERSION rv.svg favicon.png apple-touch-icon.png recovery.py release_files.py python_cache.py prepare_go.py prepare_projects.py cargo_cache.py prepare.py offline.py build_selection.py prepare_selected.py build_inventory.py build_package.py app.py vault.py dashboard.py storage.py jobs.py packages.py library.py clone.py clone_access.py clone_panel.py assistant.js preferences.py reader.py models.js ai-status.js progress.js activity.py progress.py coordination.py assistant_jobs.py nomad_files.py knowledge.py reconciliation.py enrichment.py RESTORE.md ./
COPY scripts/vault_readiness.py scripts/offline_assistant.py scripts/assistant_view.py scripts/assistant_platforms.py scripts/assistant_requirements.py scripts/assistant_reports.py scripts/assistant_help.py scripts/assistant_steps.py ./scripts/
USER vault
LABEL org.opencontainers.image.version="0.19.0-preview"
HEALTHCHECK --interval=30s --timeout=5s CMD ["python","-c","import http.client,ssl;c=http.client.HTTPSConnection('127.0.0.1',8080,context=ssl._create_unverified_context(),timeout=3);c.request('GET','/');exit(c.getresponse().status!=401)"]
ENV VAULT_REQUIRE_MOUNT=1 VAULT_DATA=/data VAULT_BIND=0.0.0.0 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["python","app.py"]
