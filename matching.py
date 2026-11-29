"""Logique pure (sans Discord) : facile à tester."""
import unicodedata


def normaliser(nom: str) -> str:
    """'Éléphant ' -> 'elephant' : compare les noms sans accents ni majuscules."""
    sans_accents = unicodedata.normalize("NFD", nom)
    sans_accents = "".join(c for c in sans_accents if unicodedata.category(c) != "Mn")
    return " ".join(sans_accents.lower().split())


def prix_max(moyenne: float, pct_sous_moyenne: float) -> float:
    """Prix maximum pour être notifié.
    Exemple : moyenne 100, pct 20 -> 80 (il faut être au moins 20 % sous la moyenne)."""
    return moyenne * (1 - pct_sous_moyenne / 100)


def doit_notifier(prix_actuel: float, moyenne: float, pct_sous_moyenne: float) -> bool:
    """True si l'enchère est assez bon marché. Au-dessus du seuil -> pas de notif."""
    return prix_actuel <= prix_max(moyenne, pct_sous_moyenne)


def reduction_pct(prix_actuel: float, moyenne: float) -> float:
    """% en dessous de la moyenne (positif = moins cher que la moyenne)."""
    return (1 - prix_actuel / moyenne) * 100
