FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
# Mission Studio trains with NumPy CEM. The legacy PPO packages remain in the full host install.
RUN --mount=type=bind,source=.,target=/build,readonly \
    grep -vE '^(stable-baselines3|matplotlib|pytest)==' requirements.txt > /tmp/studio.txt && \
    python -c 'import tomllib;print(*tomllib.load(open("/build/pyproject.toml","rb"))["project"]["optional-dependencies"]["enterprise"],sep="\n")' >> /tmp/studio.txt && \
    if [ -d /build/runs/wheels ]; then python -m pip install --no-cache-dir --no-index --find-links=/build/runs/wheels --find-links=/build/runs/enterprise-wheels -r /tmp/studio.txt; \
    else python -m pip install --no-cache-dir -r /tmp/studio.txt; fi
RUN useradd --create-home --uid 10101 studio && mkdir /data && chown studio:studio /data
COPY spaceforge_mvp/ ./spaceforge_mvp/
COPY migrations/ ./migrations/
COPY alembic.ini ./
USER studio
EXPOSE 8000
CMD ["python","-m","spaceforge_mvp.web.server","--host","0.0.0.0","--port","8000"]
