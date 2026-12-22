FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install --no-cache-dir .
COPY . .
RUN mkdir -p /app/data
EXPOSE 8000
CMD ["python", "-m", "app.main"]

