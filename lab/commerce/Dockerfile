FROM python:3.13-slim
RUN pip install --no-cache-dir --only-binary=:all: 'psycopg[binary]==3.2.13' 'redis==6.4.0'
WORKDIR /shop
COPY service.py .
USER 10001:10001
ENTRYPOINT ["python", "-B", "service.py"]
