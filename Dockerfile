FROM python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY src/bondforge /app/bondforge
COPY examples /app/examples
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=25s --timeout=3s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).read()"]
ENTRYPOINT ["python", "-m", "bondforge", "serve", "--host", "0.0.0.0"]
