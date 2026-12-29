FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# ffmpeg: audio de los videos y del dictado. psycopg2-binary trae libpq, no hace falta compilar nada.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

# La imagen de Python viene sin los .pyc de la biblioteca estándar. Sin esto se recompila en cada
# arranque en frío (el usuario del contenedor no puede guardarlos).
RUN python -m compileall -q -j 0 --invalidation-mode unchecked-hash /usr/local/lib/python3.12 || true

COPY . .
RUN python -m compileall -q --invalidation-mode unchecked-hash config recetas

# Los estáticos (admin, DRF) se juntan en la imagen y los sirve whitenoise. collectstatic no usa
# la clave, pero settings la exige al cargar.
RUN SECRET_KEY=solo-para-el-build python manage.py collectstatic --noinput

# Sin root: si alguien rompe un proceso, no es dueño del contenedor.
RUN useradd --create-home --uid 1000 pizca && chown -R pizca /app
USER pizca

EXPOSE 8000

# Cloud Run pasa el puerto en $PORT (8080); en local queda 8000. Los hilos dejan atender otros
# requests mientras un import de video espera a yt-dlp o a Gemini.
# --preload carga Django una sola vez, antes de abrir el puerto, y los workers lo heredan.
# Las migraciones NO corren acá, para no demorar cada arranque en frío: ver scripts/deploy-backend.sh.
CMD exec gunicorn config.wsgi --preload --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 --timeout 120
