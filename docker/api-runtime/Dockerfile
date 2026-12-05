FROM mqi-api:runtime-base-010453376c08

USER root

# Validate dependencies before removing build tooling.
RUN python -m pip check

# Remove the complete package installer from runtime.
RUN python -m pip uninstall --yes pip

RUN python -c "import importlib.util; assert importlib.util.find_spec('pip') is None"

RUN python -c "import fastapi, uvicorn, prometheus_client, argon2; print('PASS: Core runtime dependencies')"

USER quality

LABEL io.mqi.security.runtime="pip-free"
LABEL io.mqi.security.base-image="sha256:010453376c08358f26c4923a4eb8e94374ab40cf5f0c4d3373e5bd248a0ca246"
