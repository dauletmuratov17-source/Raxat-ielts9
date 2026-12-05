#!/usr/bin/env bash
# One-step setup / update on ahost.uz (cPanel "Setup Python App").
# Run from the cPanel Terminal:
#   cd ~/ielts && git pull && nohup bash deploy_ahost.sh > ~/setup.log 2>&1 &
# Then check progress with:  tail -n 20 ~/setup.log
set -e
cd "$(dirname "$0")"
source /home/raxatiel/virtualenv/ielts/3.14/bin/activate

if [ ! -f .env ]; then
  KEY=$(python -c 'import secrets;print(secrets.token_urlsafe(50))')
  printf 'DEBUG=False\nALLOWED_HOSTS=raxat-ielts.uz,www.raxat-ielts.uz\nSECRET_KEY=%s\n' "$KEY" > .env
  echo "Created .env"
fi

pip install --default-timeout=120 --retries 10 -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate
python manage.py create_12_tasks
mkdir -p tmp && touch tmp/restart.txt
echo "ALL DONE"
