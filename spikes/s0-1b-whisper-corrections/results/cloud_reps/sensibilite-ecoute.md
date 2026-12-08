| Cas | Réponses remplacées (texte brut) | Modèle | Erreurs (passage médian) | Mots de référence | WER médian [min–max] | Verdict |
|---|---|---|---|---|---|---|
| a) fiche nettoyée | — | large-v3-turbo_beam5 | 95 | 493 | 19.3% [19.3%–19.3%] | passe |
| a) fiche nettoyée | — | medium_beam5 | 103 | 493 | 20.9% [20.9%–22.5%] | ne passe pas |
| b) C1-02 sans « on relève » | C1-02 : « Enfin, pour mesurer tout cela avec précision » | large-v3-turbo_beam5 | 97 | 491 | 19.8% [19.8%–19.8%] | passe |
| b) C1-02 sans « on relève » | C1-02 : « Enfin, pour mesurer tout cela avec précision » | medium_beam5 | 105 | 491 | 21.4% [21.4%–23.0%] | ne passe pas |
| c) C1-03 et C1-06 tels qu'écrits | C1-03 : « Serait coûteux car la connexion est lente » ; C1-06 : « avec un débit de cinq mégabits » | large-v3-turbo_beam5 | 98 | 496 | 19.8% [19.8%–19.8%] | passe |
| c) C1-03 et C1-06 tels qu'écrits | C1-03 : « Serait coûteux car la connexion est lente » ; C1-06 : « avec un débit de cinq mégabits » | medium_beam5 | 106 | 496 | 21.4% [21.4%–23.0%] | ne passe pas |
| d) b et c ensemble | C1-02 : « Enfin, pour mesurer tout cela avec précision » ; C1-03 : « Serait coûteux car la connexion est lente » ; C1-06 : « avec un débit de cinq mégabits » | large-v3-turbo_beam5 | 100 | 494 | 20.2% [20.2%–20.2%] | ne passe pas |
| d) b et c ensemble | C1-02 : « Enfin, pour mesurer tout cela avec précision » ; C1-03 : « Serait coûteux car la connexion est lente » ; C1-06 : « avec un débit de cinq mégabits » | medium_beam5 | 108 | 494 | 21.9% [21.9%–23.5%] | ne passe pas |
