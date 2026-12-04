FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd --create-home --uid 10001 labshelf
USER labshelf
EXPOSE 8200
CMD ["uvicorn","app.api:app","--host","0.0.0.0","--port","8200"]
