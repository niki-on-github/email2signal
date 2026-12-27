FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b

# renovate: datasource=pypi depName=poetry
ARG POETRY_VERSION=2.5.3
RUN pip install poetry==${POETRY_VERSION}

WORKDIR /app

COPY pyproject.toml poetry.lock ./
COPY email2signal ./email2signal
RUN touch README.md

RUN poetry install

ENV SIGNAL_REST_URL \
    SENDER_NUMBER \
    SMTP_HOST \
    SMTP_USER \
    SMTP_PASSWORD \
    SMTP_PORT=587

EXPOSE 8025
ENTRYPOINT ["poetry", "run", "python", "-m", "email2signal.app"]
