FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip && \
    python -m pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data && python -c "from pathlib import Path; from frontend_bundle import ensure_frontend; w=Path('/app/web'); ensure_frontend(w); assert (w/'assets'/'app.js').exists(); assert (w/'assets'/'app.css').exists(); print('Frontend assets verified')"

EXPOSE 8000
CMD ["sh","-c","uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000}"]
