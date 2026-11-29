"""D'où viennent les ventes et les prix moyens.

Deux sources disponibles :

* ``MockSource`` : fausses ventes, pour tester le bot sans compte.
* ``SourceSite`` : ventes récupérées sur wiki-masters.com avec TON compte
  (email + mot de passe dans .env). Le site n'expose pas d'API publique :
  on utilise donc la session Supabase du site, comme le ferait le navigateur.

⚠️ Les règles de WikiMasters (section 3) interdisent les bots et les scripts.
Utiliser cette source avec ton compte peut entraîner un bannissement. Préfère
une API officielle si le support t'en donne une.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import random
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

# Valeurs publiques lues dans le JavaScript du site (identiques au navigateur).
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://cyrxjeppjqsxxjayfrur.supabase.co").rstrip("/")
SUPABASE_ANON_KEY = os.getenv(
    "SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImN5cnhqZXBwanFzeHhqYXlmcnVyIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzM4ODAzMzksImV4cCI6MjA4OTQ1NjMzOX0.BZluyXygNxuQGDPxFX1zG5i-cqp10CVK-8GGtuak4Rg",
)
SITE_URL = os.getenv("SITE_URL", "https://www.wiki-masters.com").rstrip("/")


@dataclass
class Enchere:
    id: str                 # identifiant unique de la vente
    carte: str              # nom de la carte
    prix_actuel: float      # prix actuel (ou prix de vente)
    fin: datetime | None    # fin de la vente (si connue)
    url: str                # lien vers la vente
    vendeur: str | None = None  # vendeur (si connu)
    card_id: str | None = None  # identifiant de la carte (pour le prix de référence)
    rarity: str | None = None   # rareté de l'exemplaire mis en vente


# --------------------------------------------------------------------------
# Fausses données
# --------------------------------------------------------------------------
class MockSource:
    """Fausses ventes pour tester le bot sans toucher au site."""

    CARTES = {"Tour Eiffel": 120, "Chat": 40, "Napoléon Ier": 300, "Python": 80}

    def __init__(self) -> None:
        self._compteur = 0

    async def encheres(self) -> list[Enchere]:
        self._compteur += 1
        carte, moyenne = random.choice(list(self.CARTES.items()))
        prix = round(moyenne * 0.8)
        return [
            Enchere(
                id=f"mock-{self._compteur}",
                carte=carte,
                prix_actuel=prix,
                fin=datetime.now(timezone.utc) + timedelta(hours=1),
                url=f"{SITE_URL}/marketplace/mock-{self._compteur}",
                vendeur="VendeurTest",
            )
        ]

    async def prix_moyen(self, carte: str) -> float | None:
        for nom, moyenne in self.CARTES.items():
            if nom.lower() == carte.lower():
                return float(moyenne)
        return None

    async def ventes_pour_cartes(self, cartes: list[str]) -> list[Enchere]:
        return await self.encheres()

    async def prix_reference(self, card_id: str | None, rarity: str | None) -> float | None:
        return None


# --------------------------------------------------------------------------
# Source réelle : wiki-masters.com avec un compte
# --------------------------------------------------------------------------
class SourceSite:
    """Se connecte au site puis lit les ventes du marketplace.

    Le site est une application Next.js protégée par Supabase. La connexion
    se fait donc sur l'API Supabase, puis on réutilise le JWT et le cookie
    ``sb-<ref>-auth-token`` exactement comme le navigateur.
    """

    def __init__(self) -> None:
        self.email = os.getenv("WIKIMASTERS_EMAIL", "").strip()
        self.password = os.getenv("WIKIMASTERS_PASSWORD", "")
        self.cookie = os.getenv("WIKIMASTERS_COOKIE", "").strip()
        self.refresh_env = os.getenv("WIKIMASTERS_REFRESH_TOKEN", "").strip()
        self.session_file = os.getenv("WIKIMASTERS_SESSION_FILE", ".wm_session.json")
        self.debug = os.getenv("SOURCE_DEBUG", "0") == "1"
        self._session: dict | None = None
        self._client: httpx.AsyncClient | None = None
        self._cartes_cache: dict[str, str] | None = None
        self._prix_cache: dict[tuple[str, str | None], tuple[float | None, float]] = {}

    # ---------- session Supabase ----------
    @property
    def _ref(self) -> str:
        return urlparse(SUPABASE_URL).hostname.split(".")[0]

    @property
    def _cookie_name(self) -> str:
        return f"sb-{self._ref}-auth-token"

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=30,
                follow_redirects=False,
                headers={"User-Agent": "Mozilla/5.0 (compatible; WikiMastersBot/1.0)"},
            )
        return self._client

    def _sauver_session(self, session: dict) -> None:
        try:
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump(session, f, ensure_ascii=False)
        except OSError:
            pass

    def _session_fichier(self) -> dict | None:
        try:
            with open(self.session_file, encoding="utf-8") as f:
                data = json.load(f)
            return data if data.get("refresh_token") else None
        except (OSError, ValueError):
            return None

    def _session_cookie(self) -> dict | None:
        """Décode le cookie ``sb-...-auth-token`` copié depuis le navigateur."""
        if not self.cookie:
            return None
        from urllib.parse import unquote

        raw = unquote(self.cookie.strip().strip('"').strip("'"))
        if raw.startswith("base64-"):
            raw = raw[7:]
        raw = raw.strip()
        raw += "=" * (-len(raw) % 4)
        try:
            data = json.loads(base64.urlsafe_b64decode(raw).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise RuntimeError(
                "WIKIMASTERS_COOKIE illisible : copie la valeur complete du cookie "
                f"{self._cookie_name} (ou {self._cookie_name}.0 + .1 colles ensemble)."
            )
        return data if isinstance(data, dict) and data.get("refresh_token") else None

    async def _login(self) -> dict:
        session = self._session_fichier()
        if session is None:
            session = self._session_cookie()
        if session is None and self.refresh_env:
            session = {"refresh_token": self.refresh_env}
        if session is not None:
            self._session = session
            if self.refresh_env and not self._session_fichier():
                self._sauver_session(session)
            if int(session.get("expires_at", 0)) - 60 <= int(time.time()):
                return await self._refresh()
            return session
        return await self._login_mot_de_passe()

    async def _login_mot_de_passe(self) -> dict:
        if not self.email or not self.password:
            raise RuntimeError(
                "Session WikiMasters absente : renseigne WIKIMASTERS_COOKIE "
                "(ou WIKIMASTERS_REFRESH_TOKEN) dans .env — voir README."
            )
        http = await self._http()
        r = await http.post(
            f"{SUPABASE_URL}/auth/v1/token",
            params={"grant_type": "password"},
            headers={"apikey": SUPABASE_ANON_KEY, "Content-Type": "application/json"},
            json={"email": self.email, "password": self.password},
        )
        if r.status_code != 200:
            if "captcha" in r.text.lower():
                raise RuntimeError(
                    "Le site exige un captcha pour la connexion email/mot de passe. "
                    "Utilise WIKIMASTERS_COOKIE (session de ton navigateur) — voir README."
                )
            raise RuntimeError(f"Connexion WikiMasters refusée ({r.status_code}) : {r.text[:300]}")
        data = r.json()
        data.setdefault("expires_at", int(time.time()) + int(data.get("expires_in", 3600)))
        self._session = data
        self._sauver_session(data)
        return data

    async def _refresh(self) -> dict:
        if not self._session or not self._session.get("refresh_token"):
            return await self._login()
        http = await self._http()
        r = await http.post(
            f"{SUPABASE_URL}/auth/v1/token",
            params={"grant_type": "refresh_token"},
            headers={"apikey": SUPABASE_ANON_KEY, "Content-Type": "application/json"},
            json={"refresh_token": self._session["refresh_token"]},
        )
        if r.status_code != 200:
            raise RuntimeError(
                "Session WikiMasters expirée. Reconnecte-toi sur le site puis copie "
                f"un nouveau cookie {self._cookie_name} dans WIKIMASTERS_COOKIE "
                f"({r.status_code} : {r.text[:200]})"
            )
        data = r.json()
        data.setdefault("expires_at", int(time.time()) + int(data.get("expires_in", 3600)))
        self._session = data
        self._sauver_session(data)
        return data

    async def _access_token(self) -> tuple[str, dict]:
        session = self._session
        if session is None:
            session = await self._login()
        elif int(session.get("expires_at", 0)) - 60 <= int(time.time()):
            session = await self._refresh()
        return session["access_token"], session

    def _cookies(self, session: dict) -> dict[str, str]:
        """Reconstruit le cookie lu par @supabase/ssr côté serveur."""
        payload = {
            "access_token": session["access_token"],
            "token_type": session.get("token_type", "bearer"),
            "expires_in": session.get("expires_in", 3600),
            "expires_at": session.get("expires_at", int(time.time()) + 3600),
            "refresh_token": session.get("refresh_token"),
            "user": session.get("user"),
        }
        raw = "base64-" + base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode()
        ).decode().rstrip("=")

        # @supabase/ssr découpe les cookies trop longs en .0, .1, ...
        if len(raw) <= 3180:
            return {self._cookie_name: raw}
        morceaux = [raw[i:i + 3180] for i in range(0, len(raw), 3180)]
        return {f"{self._cookie_name}.{i}": m for i, m in enumerate(morceaux)}

    async def _get_json(self, path: str) -> object:
        token, session = await self._access_token()
        http = await self._http()
        headers = {
            "apikey": SUPABASE_ANON_KEY,
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Referer": f"{SITE_URL}/marketplace",
        }
        r = await http.get(f"{SITE_URL}{path}", headers=headers, cookies=self._cookies(session))
        if r.status_code == 401:
            session = await self._refresh()
            headers["Authorization"] = f"Bearer {session['access_token']}"
            r = await http.get(f"{SITE_URL}{path}", headers=headers, cookies=self._cookies(session))
        # Suit une éventuelle redirection (ex. wiki-masters.com -> www.wiki-masters.com)
        from urllib.parse import urljoin

        for _ in range(3):
            if r.status_code not in (301, 302, 307, 308):
                break
            cible = r.headers.get("location")
            if not cible:
                break
            r = await http.get(urljoin(f"{SITE_URL}{path}", cible), headers=headers, cookies=self._cookies(session))
        if self.debug:
            print(f"[debug] GET {path} -> {r.status_code} ({len(r.content)} octets)", file=sys.stderr)
        if r.status_code != 200:
            raise RuntimeError(f"GET {path} -> {r.status_code} : {r.text[:300]}")
        try:
            return r.json()
        except ValueError:
            raise RuntimeError(f"GET {path} n'a pas renvoyé du JSON (reçu : {r.text[:200]!r})")

    async def _get_supabase(self, table: str) -> object:
        """Repli : lit directement une table Supabase avec le JWT utilisateur."""
        token, _ = await self._access_token()
        http = await self._http()
        params = {"select": "*", "limit": "100", "order": "created_at.desc"}
        r = await http.get(
            f"{SUPABASE_URL}/rest/v1/{table}",
            params=params,
            headers={"apikey": SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"},
        )
        if r.status_code == 400:  # pas de colonne created_at
            del params["order"]
            r = await http.get(
                f"{SUPABASE_URL}/rest/v1/{table}",
                params=params,
                headers={"apikey": SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"},
            )
        if self.debug:
            print(f"[debug] Supabase {table} -> {r.status_code}", file=sys.stderr)
        if r.status_code != 200:
            raise RuntimeError(f"Supabase {table} -> {r.status_code} : {r.text[:300]}")
        return r.json()

    async def _cartes(self) -> dict[str, str]:
        """Table `cards` (publique) : id -> titre, pour les ventes sans nom."""
        if self._cartes_cache is None:
            http = await self._http()
            r = await http.get(
                f"{SUPABASE_URL}/rest/v1/cards",
                params={"select": "id,wikipedia_title", "limit": "5000"},
                headers={"apikey": SUPABASE_ANON_KEY},
            )
            self._cartes_cache = {}
            if r.status_code == 200:
                for c in r.json():
                    if c.get("id"):
                        self._cartes_cache[str(c["id"])] = c.get("wikipedia_title") or ""
        return self._cartes_cache

    # ---------- extraction des ventes ----------
    async def encheres(self) -> list[Enchere]:
        # Authentification une seule fois par cycle (évite 4 tentatives si échec).
        await self._access_token()
        erreurs: list[str] = []
        succes = False
        cartes: dict[str, str] | None = None

        async def essayer(origine: str, attente) -> list[Enchere]:
            nonlocal cartes, succes
            try:
                data = await attente
            except Exception as exc:
                erreurs.append(f"{origine} : {exc}")
                return []
            succes = True
            if self.debug:
                apercu = json.dumps(data, ensure_ascii=False)[:1500]
                print(f"[debug] {origine} : {apercu}", file=sys.stderr)
            if cartes is None:
                try:
                    cartes = await self._cartes()
                except Exception:
                    cartes = {}
            return _extraire_ventes(data, cartes)

        # Le site expose /api/marketplace ; les autres chemins ne servent que
        # si le format change un jour.
        ventes = await essayer("/api/marketplace", self._get_json("/api/marketplace"))
        if ventes:
            return ventes
        for path in ("/api/marketplace/auctions", "/api/marketplace/listings"):
            ventes = await essayer(path, self._get_json(path))
            if ventes:
                return ventes
        ventes = await essayer("supabase:auctions", self._get_supabase("auctions"))
        if ventes:
            return ventes

        if not succes:
            raise RuntimeError("Impossible de lire les ventes :\n" + "\n".join(erreurs))
        return []

    async def ventes_pour_cartes(self, cartes: list[str]) -> list[Enchere]:
        """Recherche ciblée : une requête par carte suivie (paramètre ``q``)."""
        await self._access_token()
        from urllib.parse import urlencode

        delai = float(os.getenv("DELAI_RECHERCHE", "1.2"))
        resultat: dict[str, Enchere] = {}
        for i, carte in enumerate(dict.fromkeys(cartes)):
            if i:
                await asyncio.sleep(delai)
            query = urlencode({"page": 1, "limit": 50, "sort": "recent", "q": carte})
            try:
                data = await self._get_json(f"/api/marketplace?{query}")
            except Exception as exc:
                if self.debug:
                    print(f"[debug] recherche {carte!r} -> {exc}", file=sys.stderr)
                continue
            for vente in _extraire_ventes(data, None):
                resultat[vente.id] = vente
        return list(resultat.values())

    async def prix_reference(self, card_id: str | None, rarity: str | None) -> float | None:
        """Prix de référence du marché pour cette carte et cette rareté.

        Utilise l'historique officiel du site (moyenne de la dernière semaine
        de ventes). Renvoie None si le site n'a pas encore assez de données.
        """
        if not card_id:
            return None
        cle = (str(card_id), rarity)
        maintenant = time.time()
        en_cache = self._prix_cache.get(cle)
        if en_cache and maintenant < en_cache[1]:
            return en_cache[0]

        prix: float | None = None
        try:
            data = await self._get_json(f"/api/marketplace/cards/{card_id}/price-history")
            prix = _prix_historique(data, rarity)
        except Exception as exc:
            if self.debug:
                print(f"[debug] prix reference {card_id} ({rarity}) -> {exc}", file=sys.stderr)

        heures = float(os.getenv("REF_CACHE_HEURES", "12"))
        ttl = heures * 3600 if prix is not None else 900  # 15 min si échec
        self._prix_cache[cle] = (prix, maintenant + ttl)
        return prix

    async def prix_moyen(self, carte: str) -> float | None:
        # Le marketplace ne publie pas de prix moyen fiable par carte.
        return None


# --------------------------------------------------------------------------
# Analyse tolérante de la réponse JSON (le format peut changer)
# --------------------------------------------------------------------------
_CLEFS_LISTE = ("auctions", "items", "listings", "sales", "results", "data", "records")
_CLEFS_NOM = ("card_name", "card_title", "carte", "cardName", "name", "title", "nom", "wikipedia_title")
_CLEFS_PRIX = (
    "effective_bid", "current_bid", "price", "prix", "base_amount",
    "listing_base_amount", "final_price", "buy_now_price", "amount", "montant",
)
_CLEFS_ID = ("id", "auction_id", "listing_id", "sale_id")
_CLEFS_FIN = ("end_at", "ends_at", "end_time", "expires_at", "fin", "closed_at")
_CLEFS_VENDEUR = ("seller_name", "seller_username", "username", "vendeur", "owner_name")


def _premier(d: dict, clefs: tuple[str, ...]):
    for k in clefs:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _nom_carte(d: dict, cartes: dict[str, str] | None = None) -> str | None:
    for k in ("card", "cards"):
        v = d.get(k)
        if isinstance(v, dict):
            nom = _premier(v, _CLEFS_NOM)
            if nom:
                return str(nom)
        elif isinstance(v, str):
            return v
    nom = _premier(d, _CLEFS_NOM)
    if nom:
        return str(nom)
    if cartes:
        for k in ("card_id", "cardId", "carte_id"):
            cid = d.get(k)
            if cid and str(cid) in cartes and cartes[str(cid)]:
                return cartes[str(cid)]
    return None


def _vendeur(d: dict) -> str | None:
    for k in ("seller", "vendeur", "owner", "user"):
        v = d.get(k)
        if isinstance(v, dict):
            nom = _premier(v, _CLEFS_VENDEUR) or _premier(v, ("display_name", "pseudo"))
            if nom:
                return str(nom)
        elif isinstance(v, str):
            return v
    nom = _premier(d, _CLEFS_VENDEUR)
    return str(nom) if nom else None


def _nombre(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", v.replace(" ", ""))
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def _date(v) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def _candidats(obj, profondeur: int = 0):
    """Parcourt le JSON et renvoie les listes de dicts plausibles."""
    if profondeur > 6:
        return
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            yield obj
        for x in obj:
            yield from _candidats(x, profondeur + 1)
    elif isinstance(obj, dict):
        for cle in _CLEFS_LISTE:
            v = obj.get(cle)
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                yield v
        for v in obj.values():
            if isinstance(v, (list, dict)):
                yield from _candidats(v, profondeur + 1)


def _extraire_ventes(data: object, cartes: dict[str, str] | None = None) -> list[Enchere]:
    meilleure: list[dict] = []
    for liste in _candidats(data):
        score = sum(
            1
            for x in liste
            if _nom_carte(x, cartes) and _nombre(_premier(x, _CLEFS_PRIX)) is not None
        )
        if score > sum(
            1
            for x in meilleure
            if _nom_carte(x, cartes) and _nombre(_premier(x, _CLEFS_PRIX)) is not None
        ):
            meilleure = liste
    if not meilleure and isinstance(data, list):
        meilleure = [x for x in data if isinstance(x, dict)]

    ventes: list[Enchere] = []
    for item in meilleure:
        statut = item.get("status")
        if statut and str(statut).lower() not in ("active", "live", "open", "available"):
            continue
        carte = _nom_carte(item, cartes)
        prix = _nombre(_premier(item, _CLEFS_PRIX))
        if not carte or prix is None:
            continue
        ident = _premier(item, _CLEFS_ID) or f"{carte}-{prix}-{item.get('created_at', '')}"
        vendeur = _vendeur(item)
        carte_obj = item.get("card") if isinstance(item.get("card"), dict) else {}
        card_id = carte_obj.get("id") or item.get("card_id")
        rarity = item.get("snapshot_rarity") or carte_obj.get("rarity")
        ventes.append(
            Enchere(
                id=str(ident),
                carte=carte,
                prix_actuel=prix,
                fin=_date(_premier(item, _CLEFS_FIN)),
                url=f"{SITE_URL}/marketplace/{ident}",
                vendeur=str(vendeur) if vendeur else None,
                card_id=str(card_id) if card_id else None,
                rarity=str(rarity) if rarity else None,
            )
        )
    return ventes


def _prix_historique(data: object, rarity: str | None) -> float | None:
    """Moyenne la plus récente de l'historique de ventes pour cette rareté."""
    if not isinstance(data, dict):
        return None
    by_rarity = data.get("by_rarity") or {}
    if not isinstance(by_rarity, dict) or not by_rarity:
        return None
    bloc = by_rarity.get(rarity) if rarity else None
    if not isinstance(bloc, dict) and not rarity and len(by_rarity) == 1:
        bloc = next(iter(by_rarity.values()))
    if not isinstance(bloc, dict):
        return None
    for periode in ("weekly", "monthly"):
        entrees = [
            e
            for e in bloc.get(periode, [])
            if isinstance(e, dict) and e.get("avg") is not None and (e.get("count") or 0) > 0
        ]
        if entrees:
            return float(entrees[-1]["avg"])
    return None


def get_source():
    if os.getenv("SOURCE", "mock") == "mock":
        return MockSource()
    return SourceSite()


async def rechercher_cartes(prefixe: str, limite: int = 25) -> list[str]:
    """Autocomplétion : cherche des noms de cartes réels dans la table `cards`."""
    q = " ".join(prefixe.replace(",", " ").replace("(", " ").replace(")", " ").split())
    if os.getenv("SOURCE", "mock") == "mock":
        return [n for n in MockSource.CARTES if q.lower() in n.lower()][:limite]
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.get(
            f"{SUPABASE_URL}/rest/v1/cards",
            params={
                "select": "wikipedia_title",
                "wikipedia_title": f"ilike.*{q}*",
                "order": "pageviews.desc",
                "limit": str(limite),
            },
            headers={"apikey": SUPABASE_ANON_KEY},
        )
        if r.status_code != 200:
            return []
        return [row["wikipedia_title"] for row in r.json() if row.get("wikipedia_title")]


# --------------------------------------------------------------------------
# Diagnostic : python sources.py
# --------------------------------------------------------------------------
if __name__ == "__main__":
    import asyncio

    from dotenv import load_dotenv

    load_dotenv()

    async def _main() -> None:
        src = SourceSite()
        ventes = await src.encheres()
        print(f"{len(ventes)} vente(s) récupérée(s)")
        for v in ventes[:10]:
            print(f"- {v.carte} : {v.prix_actuel:g} (id={v.id})")
        if not ventes:
            print("Aucune vente reconnue : active SOURCE_DEBUG=1 et colle la sortie [debug].")

    asyncio.run(_main())
