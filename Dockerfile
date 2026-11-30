FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY football football
RUN useradd --system --uid 10001 football
USER football
EXPOSE 8080
CMD ["uvicorn","football.api:app","--host","0.0.0.0","--port","8080"]
