"""Test d'intégration du vrai modèle SigLIP 2 (téléchargé depuis Hugging Face).

Lancé par la CI avec ARCHIVISION_REAL_VISION=1 ; ignoré sinon (hors ligne, poste de développement).
Vérifie que des descriptions en français retrouvent la bonne image parmi quatre images de test OpenCV
et affiche les scores, qui servent à régler le seuil « Seuil recherche visuelle ».
"""
import os
import urllib.request

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("ARCHIVISION_REAL_VISION") != "1",
                                reason="test du vrai modèle SigLIP 2 : ARCHIVISION_REAL_VISION=1")

IMAGES = {"baboon": "un singe", "fruits": "une corbeille de fruits", "building": "un grand bâtiment",
          "lena": "une femme avec un chapeau"}


def test_french_queries_find_the_right_image(tmp_path, home):
    from archivision.ai.vision import SiglipEmbedder, read_image

    paths = {}
    for name in IMAGES:
        paths[name] = tmp_path / f"{name}.jpg"
        urllib.request.urlretrieve(f"https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/{name}.jpg",
                                   paths[name])
    emb = SiglipEmbedder(threads=2)
    imgs = emb.images([read_image(paths[n]) for n in IMAGES])
    assert imgs.shape == (4, 768) and np.allclose(np.linalg.norm(imgs, axis=1), 1, atol=1e-3)
    texts = np.stack([emb.text(q) for q in IMAGES.values()])
    sims = texts @ imgs.T
    lines = ["requête \\ image : " + " | ".join(IMAGES)]
    for q, row in zip(IMAGES.values(), sims):
        lines.append(f"{q:28s} " + " | ".join(f"{v:+.3f}" for v in row))
    report = "\n".join(lines)
    print("\nSIGLIP-SCORES\n" + report)
    assert list(sims.argmax(axis=1)) == [0, 1, 2, 3], report
    # écart entre bonne image et la meilleure des autres : sert à vérifier que le seuil par défaut est sensé
    diag = np.diag(sims)
    others = np.where(np.eye(4, dtype=bool), -1, sims).max(axis=1)
    print("marge minimale :", float((diag - others).min()), "score correct minimal :", float(diag.min()))
