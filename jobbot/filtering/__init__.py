"""Filtrage des offres : règles déterministes puis contre-vérification IA optionnelle."""

from .rules import FilterConfig, Verdict, evaluate

__all__ = ["FilterConfig", "Verdict", "evaluate"]
