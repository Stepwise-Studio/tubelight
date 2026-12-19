FROM python:3.14-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHON_DOTENV_DISABLED=1 FASTEMBED_CACHE_PATH=/data/models
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY tubelight_storage tubelight_storage
COPY teammates teammates
COPY runner runner
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"]
