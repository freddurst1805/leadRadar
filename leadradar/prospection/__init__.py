"""Prospection — outil autonome hébergé dans LeadRadar.

Trouve des commerces (OpenStreetMap ou liste d'adresses collée), diagnostique leur site
(certificat, mobile, CMS dépassé, lenteur, erreurs visibles…) et prépare le message de prise de contact.

Volontairement indépendant du radar d'annonces : sa propre base (`data/prospection.db`),
ses propres routes (`/api/prospection/...`) et sa propre page (`web/prospection.js`).
"""
from .service import ProspectionService

__all__ = ["ProspectionService"]
