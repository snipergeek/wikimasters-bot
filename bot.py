"""Bot Discord : notifie les nouvelles ventes du marketplace WikiMasters
uniquement pour les cartes que tu as choisies avec /suivre."""
import logging
import os
import sqlite3
import statistics

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

from matching import normaliser
from sources import get_source, rechercher_cartes

load_dotenv()
TOKEN = (os.getenv("DISCORD_TOKEN") or "").strip()
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))
DB_PATH = os.getenv("DB_PATH", "bot.db")
# Au premier démarrage, les ventes déjà en ligne ne sont pas annoncées
# (sinon le salon serait inondé). Mets 1 pour les annoncer quand même.
NOTIFIER_EXISTANTES = os.getenv("NOTIFIER_EXISTANTES", "0") == "1"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("wikibot")

# ---------- Base de données (SQLite, un simple fichier) ----------
db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS serveur (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER
    );
    CREATE TABLE IF NOT EXISTS suivi (
        guild_id INTEGER, user_id INTEGER,
        carte_norm TEXT, carte_aff TEXT,
        seuil REAL DEFAULT 0,             -- % minimum sous le prix de référence
        PRIMARY KEY (guild_id, user_id, carte_norm)
    );
    -- ventes déjà traitées : évite de notifier deux fois la même annonce
    CREATE TABLE IF NOT EXISTS vente_vue (
        vente_id TEXT PRIMARY KEY,
        vu_le TEXT DEFAULT CURRENT_TIMESTAMP
    );
    -- mode de notification choisi par chaque membre : 'serveur' ou 'mp'
    CREATE TABLE IF NOT EXISTS pref_notif (
        guild_id INTEGER, user_id INTEGER,
        mode TEXT DEFAULT 'serveur',
        PRIMARY KEY (guild_id, user_id)
    );
    """
)

# Migration douce : ajoute la colonne aux bases créées avant cette version.
colonnes_suivi = {r["name"] for r in db.execute("PRAGMA table_info(suivi)")}
if "seuil" not in colonnes_suivi:
    db.execute("ALTER TABLE suivi ADD COLUMN seuil REAL DEFAULT 0")
    db.commit()

source = get_source()
intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)


# ---------- Commandes ----------
@tree.command(name="canal", description="Choisir le salon des notifications (admin)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def canal(inter: discord.Interaction, salon: discord.TextChannel):
    db.execute(
        "INSERT INTO serveur (guild_id, channel_id) VALUES (?, ?) "
        "ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id",
        (inter.guild_id, salon.id),
    )
    db.commit()
    await inter.response.send_message(f"Notifications dans {salon.mention} ✅")


@tree.command(name="notifications", description="Choisir comment tu reçois les alertes de ventes")
@app_commands.guild_only()
@app_commands.describe(mode="Serveur = ping @ dans le salon, MP = message privé")
@app_commands.choices(
    mode=[
        app_commands.Choice(name="Serveur (@ dans le salon)", value="serveur"),
        app_commands.Choice(name="Message privé (MP)", value="mp"),
    ]
)
async def notifications(inter: discord.Interaction, mode: app_commands.Choice[str]):
    db.execute(
        "INSERT INTO pref_notif (guild_id, user_id, mode) VALUES (?, ?, ?) "
        "ON CONFLICT(guild_id, user_id) DO UPDATE SET mode=excluded.mode",
        (inter.guild_id, inter.user.id, mode.value),
    )
    db.commit()
    if mode.value == "mp":
        texte = (
            "C'est noté : je t'enverrai les alertes en **message privé**.\n"
            "Pense à autoriser les MP des membres du serveur, sinon Discord les bloquera."
        )
    else:
        texte = "C'est noté : je te pingerai avec ton **@ dans le salon** des notifications."
    await inter.response.send_message(texte, ephemeral=True)


@tree.command(
    name="suivre",
    description="Suivre une carte, avec un % minimum sous le prix de référence",
)
@app_commands.guild_only()
@app_commands.describe(
    carte="Nom de la carte (tape pour voir des suggestions)",
    pourcentage="Ex. 20 = seulement si c'est au moins 20 % sous le prix du marché (0 = au prix ou moins)",
)
async def suivre(
    inter: discord.Interaction,
    carte: str,
    pourcentage: app_commands.Range[float, 0, 95] | None = None,
):
    seuil = float(pourcentage) if pourcentage is not None else 0.0
    db.execute(
        "INSERT INTO suivi (guild_id, user_id, carte_norm, carte_aff, seuil) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(guild_id, user_id, carte_norm) DO UPDATE SET "
        "carte_aff=excluded.carte_aff, seuil=excluded.seuil",
        (inter.guild_id, inter.user.id, normaliser(carte), carte.strip(), seuil),
    )
    db.commit()
    if seuil > 0:
        condition = f"au moins **{seuil:g} % sous le prix de référence** du marché"
    else:
        condition = "**au prix de référence ou en dessous** (jamais au-dessus)"
    await inter.response.send_message(
        f"C'est noté : je te préviens des nouvelles ventes de **{carte.strip()}** "
        f"seulement si elles sont {condition}.\n"
        "Tu peux relancer /suivre avec un autre pourcentage pour ajuster cette carte.",
        ephemeral=True,
    )


@suivre.autocomplete("carte")
async def suivre_autocomplete(inter: discord.Interaction, current: str):
    try:
        noms = await rechercher_cartes(current)
    except Exception:
        noms = []
    await inter.response.autocomplete(
        [app_commands.Choice(name=n[:100], value=n[:100]) for n in noms[:25]]
    )


@tree.command(name="oublier", description="Ne plus suivre une carte")
@app_commands.guild_only()
async def oublier(inter: discord.Interaction, carte: str):
    cur = db.execute(
        "DELETE FROM suivi WHERE guild_id=? AND user_id=? AND carte_norm=?",
        (inter.guild_id, inter.user.id, normaliser(carte)),
    )
    db.commit()
    msg = "Carte retirée ✅" if cur.rowcount else "Tu ne suivais pas cette carte."
    await inter.response.send_message(msg, ephemeral=True)


@tree.command(name="liste", description="Voir les cartes dont tu suis les ventes")
@app_commands.guild_only()
async def liste(inter: discord.Interaction):
    rows = db.execute(
        "SELECT carte_aff, seuil FROM suivi WHERE guild_id=? AND user_id=? ORDER BY carte_aff",
        (inter.guild_id, inter.user.id),
    ).fetchall()
    if not rows:
        await inter.response.send_message(
            "Tu ne suis aucune carte. Utilise /suivre pour en ajouter.", ephemeral=True
        )
        return
    lignes = []
    for r in rows:
        seuil = float(r["seuil"] or 0)
        filtre = (
            f"≥ {seuil:g} % sous le prix du marché"
            if seuil > 0
            else "au prix du marché ou moins"
        )
        lignes.append(f"• **{r['carte_aff']}** — {filtre}")
    await inter.response.send_message(
        "Cartes suivies :\n" + "\n".join(lignes), ephemeral=True
    )


# ---------- Surveillance ----------
async def _salon(guild_id: int):
    row = db.execute("SELECT channel_id FROM serveur WHERE guild_id=?", (guild_id,)).fetchone()
    if not row or not row["channel_id"]:
        return None
    return bot.get_channel(row["channel_id"])


def _embed_vente(v, reference: float | None = None) -> discord.Embed:
    embed = discord.Embed(
        title=f"💰 Nouvelle vente : {v.carte}",
        url=v.url or None,
        color=0x2ECC71,
    )
    embed.add_field(name="Prix", value=f"{v.prix_actuel:g}")
    if reference is not None and reference > 0:
        embed.add_field(name="Prix de référence", value=f"{reference:g}")
        ecart = (reference - v.prix_actuel) / reference * 100
        if ecart > 0:
            embed.add_field(name="Sous le marché", value=f"-{ecart:.0f} %")
        elif ecart < 0:
            embed.add_field(name="Au-dessus du marché", value=f"+{abs(ecart):.0f} %")
    else:
        embed.add_field(name="Prix de référence", value="inconnu", inline=False)
    if v.vendeur:
        embed.add_field(name="Vendeur", value=v.vendeur)
    if v.fin:
        embed.add_field(name="Fin", value=discord.utils.format_dt(v.fin, "R"), inline=False)
    if v.url:
        embed.add_field(name="Lien", value=v.url, inline=False)
    return embed


@tasks.loop(seconds=POLL_SECONDS)
async def verifier():
    cartes = [
        r["carte_aff"]
        for r in db.execute("SELECT DISTINCT carte_aff FROM suivi ORDER BY carte_aff").fetchall()
    ]
    if not cartes:
        return  # aucune carte suivie : inutile d'interroger le site

    try:
        ventes = await source.ventes_pour_cartes(cartes)
    except Exception:
        log.exception("Impossible de récupérer les ventes")
        return
    if not ventes:
        return

    premiere_fois = db.execute("SELECT COUNT(*) AS n FROM vente_vue").fetchone()["n"] == 0

    # Prix des annonces actives, par carte + rareté : sert de repli quand le
    # site n'a pas encore d'historique de ventes pour la carte.
    prix_actifs: dict[tuple[str, str | None], list[tuple[str, float]]] = {}
    for a in ventes:
        cle = (normaliser(a.carte), a.rarity)
        prix_actifs.setdefault(cle, []).append((a.id, a.prix_actuel))

    for v in ventes:
        deja = db.execute("SELECT 1 FROM vente_vue WHERE vente_id=?", (v.id,)).fetchone()
        if deja:
            continue
        if premiere_fois and not NOTIFIER_EXISTANTES:
            db.execute("INSERT OR IGNORE INTO vente_vue (vente_id) VALUES (?)", (v.id,))
            continue  # première collecte : on mémorise sans spammer

        suiveurs = db.execute(
            """
            SELECT s.guild_id, s.user_id, COALESCE(s.seuil, 0) AS seuil,
                   COALESCE(p.mode, 'serveur') AS mode
            FROM suivi s
            LEFT JOIN pref_notif p
              ON p.guild_id = s.guild_id AND p.user_id = s.user_id
            WHERE s.carte_norm = ?
            """,
            (normaliser(v.carte),),
        ).fetchall()
        if not suiveurs:
            db.execute("INSERT OR IGNORE INTO vente_vue (vente_id) VALUES (?)", (v.id,))
            continue

        # Prix de référence du marché : historique officiel du site, sinon
        # médiane des autres annonces actives de la même carte et rareté.
        reference = await source.prix_reference(v.card_id, v.rarity)
        if reference is None:
            autres = [
                prix
                for ident, prix in prix_actifs.get((normaliser(v.carte), v.rarity), [])
                if ident != v.id
            ]
            if autres:
                reference = float(statistics.median(autres))

        # Ne garde que les membres dont le seuil est respecté : on ne notifie
        # jamais une annonce au-dessus du prix de référence.
        retenus = []
        for s in suiveurs:
            seuil = float(s["seuil"] or 0)
            if reference is not None and v.prix_actuel > reference * (1 - seuil / 100.0):
                continue
            retenus.append(s)
        if not retenus:
            # Pas encore intéressante : on ne la marque pas vue pour pouvoir
            # la notifier plus tard si le prix baisse.
            continue

        db.execute("INSERT OR IGNORE INTO vente_vue (vente_id) VALUES (?)", (v.id,))

        # Sépare ceux qui veulent un ping salon de ceux qui veulent un MP.
        par_serveur: dict[int, dict[str, list[int]]] = {}
        for s in retenus:
            groupes = par_serveur.setdefault(s["guild_id"], {"serveur": [], "mp": []})
            groupes["mp" if s["mode"] == "mp" else "serveur"].append(s["user_id"])

        for guild_id, groupes in par_serveur.items():
            if groupes["serveur"]:
                salon = await _salon(guild_id)
                if salon is None:
                    log.warning("Aucun salon configure pour le serveur %s", guild_id)
                else:
                    mentions = " ".join(f"<@{u}>" for u in groupes["serveur"])
                    try:
                        await salon.send(
                            mentions,
                            embed=_embed_vente(v, reference),
                            allowed_mentions=discord.AllowedMentions(users=True),
                        )
                    except discord.HTTPException:
                        log.exception("Envoi impossible dans le salon %s", salon.id)

            for user_id in groupes["mp"]:
                user = bot.get_user(user_id)
                if user is None:
                    try:
                        user = await bot.fetch_user(user_id)
                    except discord.HTTPException:
                        log.exception("Utilisateur %s introuvable pour le MP", user_id)
                        continue
                try:
                    await user.send(embed=_embed_vente(v, reference))
                except discord.Forbidden:
                    log.warning(
                        "MP bloque par l'utilisateur %s (parametres de confidentialite Discord)",
                        user_id,
                    )
                except discord.HTTPException:
                    log.exception("Envoi du MP impossible pour %s", user_id)

    db.commit()


@bot.event
async def on_ready():
    await tree.sync()
    if not verifier.is_running():
        verifier.start()
    log.info("Connecté en tant que %s", bot.user)


if __name__ == "__main__":
    if not TOKEN or TOKEN in {"colle_ton_token_ici", "ton_token", "token"}:
        raise SystemExit(
            "DISCORD_TOKEN invalide ou encore sur l'exemple.\n"
            "1. Va sur https://discord.com/developers/applications\n"
            "2. Choisis ton application > onglet Bot\n"
            "3. Clique sur Reset Token puis Copy\n"
            "4. Colle-le dans .env apres DISCORD_TOKEN= (sans guillemets ni espaces)\n"
            "5. Relance launch.bat"
        )
    bot.run(TOKEN)
