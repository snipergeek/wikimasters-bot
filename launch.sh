#!/usr/bin/env bash
# Lancement du bot Discord WikiMasters sur Ubuntu / Debian.
# Usage : ./launch.sh
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

echo "============================================"
echo "  Bot Discord - ventes WikiMasters"
echo "============================================"
echo

# --- Python présent ? ---
if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERREUR] python3 n'est pas installé."
    echo "         sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
    exit 1
fi

# --- Environnement virtuel (isolé, pas besoin de sudo pour pip) ---
if [ ! -d ".venv" ]; then
    echo "[INFO] Création de l'environnement virtuel .venv ..."
    if ! python3 -m venv .venv; then
        echo
        echo "[ERREUR] Impossible de créer le venv."
        echo "         Installe le paquet : sudo apt install -y python3-venv"
        exit 1
    fi
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# --- Fichier .env présent ? ---
if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        cp ".env.example" ".env"
        echo "[INFO] Fichier .env créé à partir de .env.example."
        echo "       Édite-le (nano .env) et remplis DISCORD_TOKEN et"
        echo "       WIKIMASTERS_COOKIE, puis relance ./launch.sh"
        exit 0
    else
        echo "[ERREUR] .env et .env.example sont absents."
        exit 1
    fi
fi

# --- Token Discord encore sur l'exemple ? ---
if grep -q "colle_ton_token_ici" ".env"; then
    echo "[INFO] Le token Discord n'est pas encore renseigné dans .env."
    echo "       Va sur https://discord.com/developers/applications"
    echo "       Application > onglet Bot > Reset Token > Copy,"
    echo "       puis colle-le après DISCORD_TOKEN= (nano .env)."
    exit 0
fi

# --- Dépendances installées ? ---
if ! python -c "import discord, httpx, dotenv" >/dev/null 2>&1; then
    echo "[INFO] Installation des dépendances..."
    python -m pip install --upgrade pip
    if ! python -m pip install -r requirements.txt; then
        echo
        echo "[ERREUR] Installation impossible. Vérifie ta connexion Internet."
        exit 1
    fi
fi

echo "[INFO] Démarrage du bot... (Ctrl+C pour l'arrêter)"
echo
exec python bot.py
