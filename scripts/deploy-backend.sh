#!/usr/bin/env bash
# Deploy del backend: sube la revisión nueva sin tráfico, corre las migraciones con esa misma imagen
# y recién entonces le pasa el tráfico. Si algo falla, sigue atendiendo la revisión anterior.
set -euo pipefail
cd "$(dirname "$0")/.."

SERVICE=pizca
JOB=pizca-migrar
FLAGS=(--project pizca-yorlano --region us-east5)

echo "==> Build y revisión nueva, sin tráfico"
gcloud run deploy "$SERVICE" --source backend "${FLAGS[@]}" --no-traffic --max-instances=1 \
  --allow-unauthenticated --memory 1Gi --timeout 300 --quiet

echo "==> Migraciones"
# El job usa las variables del servicio, así hay un solo lugar donde cambiarlas. Pasan por un
# archivo temporal para que los secretos no queden en la línea de comandos ni en el log.
ENV_FILE=$(mktemp)
trap 'rm -f "$ENV_FILE"' EXIT
IMAGE=$(gcloud run services describe "$SERVICE" "${FLAGS[@]}" --format json | python3 -c '
import json, sys
container = json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0]
with open(sys.argv[1], "w") as f:
    json.dump({e["name"]: e.get("value", "") for e in container["env"]}, f)  # JSON es YAML válido
print(container["image"])
' "$ENV_FILE")
gcloud run jobs deploy "$JOB" "${FLAGS[@]}" --image "$IMAGE" --env-vars-file "$ENV_FILE" \
  --command sh --args='-c,python manage.py migrate --noinput && python manage.py crear_cliente_mcp' \
  --memory 1Gi --max-retries 0 --task-timeout 10m --quiet
gcloud run jobs execute "$JOB" "${FLAGS[@]}" --wait --quiet

echo "==> Tráfico a la revisión nueva"
gcloud run services update-traffic "$SERVICE" "${FLAGS[@]}" --to-latest --quiet

URL=$(gcloud run services describe "$SERVICE" "${FLAGS[@]}" --format 'value(status.url)')
curl -fsS --max-time 60 "$URL/api/ping/"
echo " <- $URL/api/ping/"
