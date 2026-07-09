FROM python:3.11-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY researchshelf ./researchshelf
RUN pip install --no-cache-dir .

ENV RESEARCHSHELF_DATA_DIR=/data
VOLUME ["/data"]
EXPOSE 8340

CMD ["researchshelf"]
