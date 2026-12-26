#!/usr/bin/env bash
set -e
WORKDIR="$(pwd)"
CURRENT_USER="$(whoami)"

if [ ! -f /swapfile ]; then
  sudo fallocate -l 1G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip unzip
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

sed -e "s|__USER__|${CURRENT_USER}|g" -e "s|__WORKDIR__|${WORKDIR}|g"   deploy/quant_bot.service.template | sudo tee /etc/systemd/system/quant_bot.service >/dev/null

sudo systemctl daemon-reload
sudo systemctl restart quant_bot
sudo systemctl status quant_bot --no-pager
