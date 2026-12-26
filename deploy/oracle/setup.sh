#!/usr/bin/env bash
# One-time VM preparation (Ubuntu on Oracle Cloud). Review before running; it needs sudo.
set -euo pipefail
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
# Oracle's Ubuntu images ship restrictive iptables rules: open web ports (also open 80/443 in the VCN security list).
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo sh -c 'command -v netfilter-persistent >/dev/null && netfilter-persistent save || true'
mkdir -p persist
sudo chown -R 10001:10001 persist   # the container runs as UID/GID 10001 (non-root)
echo "Done. Copy deploy/oracle/.env.example to deploy/oracle/.env, fill it in, then run docker compose (see docs/DEPLOY_ORACLE_FREE.md)."
