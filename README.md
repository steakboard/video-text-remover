# Video Text Remover

Efface le texte d'une vidéo (sous-titres, légendes, logos) en reconstruisant le fond.

## Obtenir l'installateur .exe
1. Crée un dépôt GitHub et envoie-y tout ce dossier (y compris `.github/`).
2. Onglet **Actions** → *Build Windows installer* → **Run workflow**.
3. Quand c'est vert, ouvre l'exécution → section **Artifacts** → télécharge `VideoTextRemover-Setup`.
   (Variante : `git tag v1.0 && git push --tags` publie l'installateur dans **Releases**.)
4. Dézippe, double-clique `VideoTextRemover-Setup.exe`.

## Utilisation
1. Choisis une vidéo. 2. Dessine un rectangle autour du texte. 3. Clique « Supprimer le texte ».
Windows peut afficher « SmartScreen » car l'exe n'est pas signé : *Informations complémentaires → Exécuter quand même*.
