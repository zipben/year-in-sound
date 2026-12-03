FROM python:3.12-alpine
RUN apk add --no-cache ffmpeg tzdata
WORKDIR /app
COPY yearinsound.py ./
COPY web ./web
ENV OUT_DIR=/data PORT=8080 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8080
ENTRYPOINT ["python3", "/app/yearinsound.py"]
CMD ["serve"]
